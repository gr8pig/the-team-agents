"""Durable suggestions, bounded peer reviews and experiment provenance (stdlib only).

The existing API transport authenticates callers. Actor names are attribution supplied
by trusted clients, not independent agent credentials; model workers can only review.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
import uuid

ACTIVE = {'proposed', 'discussing', 'ready'}
TERMINAL = {'verified', 'inconclusive', 'unsuccessful', 'rejected'}
STANCES = {'support', 'challenge', 'question', 'alternative', 'decline'}


def now():
    return datetime.now(timezone.utc).isoformat().replace('+00:00', 'Z')


class IdeaError(Exception):
    def __init__(self, text, status=400):
        super().__init__(text)
        self.status = status


def text(body, key, limit=4000, optional=False):
    value = body.get(key, '')
    if not isinstance(value, str) or len(value) > limit or (not optional and not value.strip()):
        raise IdeaError(f'{key} must be {"an optional" if optional else "a non-empty"} string (max {limit})')
    return value.strip()


def evidence(body, required=False):
    items = body.get('evidence', [])
    if not isinstance(items, list) or len(items) > 10 or (required and not items):
        raise IdeaError('evidence must contain 1–10 source references' if required else 'evidence must be an array of at most 10 sources')
    if any(not isinstance(v, str) or not v.strip() or len(v) > 1000 for v in items):
        raise IdeaError('each evidence source must be a non-empty string (max 1000)')
    return [v.strip() for v in items]


class IdeaStore:
    def __init__(self, path):
        self.path = str(path)

    @contextmanager
    def db(self):
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.path, timeout=35)
        db.row_factory = sqlite3.Row
        try:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS ideas (
                    id TEXT PRIMARY KEY, project TEXT NOT NULL, author TEXT NOT NULL,
                    recipient TEXT NOT NULL, state TEXT NOT NULL, fingerprint TEXT NOT NULL,
                    updated_at TEXT NOT NULL, data TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS ideas_project ON ideas(project, updated_at);
                CREATE TABLE IF NOT EXISTS reviews (
                    id TEXT PRIMARY KEY, idea_id TEXT NOT NULL, status TEXT NOT NULL,
                    day TEXT NOT NULL, lease TEXT, reserved_tokens INTEGER NOT NULL,
                    used_tokens INTEGER, data TEXT NOT NULL);
            ''')
            db.execute('BEGIN IMMEDIATE')
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def _get(self, db, idea_id):
        row = db.execute('SELECT data FROM ideas WHERE id=?', (idea_id,)).fetchone()
        if not row:
            raise IdeaError('idea not found', 404)
        return json.loads(row['data'])

    def get(self, idea_id):
        with self.db() as db:
            return self._get(db, idea_id)

    def list(self, profile=None, project=None):
        conditions, args = [], []
        if profile:
            conditions.append('(author=? OR recipient=?)')
            args += [profile, profile]
        if project:
            conditions.append('project=?')
            args.append(project)
        where = ' WHERE ' + ' AND '.join(conditions) if conditions else ''
        with self.db() as db:
            return [json.loads(r[0]) for r in db.execute('SELECT data FROM ideas' + where + ' ORDER BY updated_at DESC LIMIT 200', args)]

    def _save(self, db, idea):
        db.execute('UPDATE ideas SET recipient=?,state=?,updated_at=?,data=? WHERE id=?',
                   (idea['recipient'], idea['state'], idea['updated_at'], json.dumps(idea), idea['id']))

    def _event(self, idea, kind, actor, message, **extra):
        stamp = now()
        idea['events'].append({'id': uuid.uuid4().hex, 'kind': kind, 'actor': actor,
                              'text': message, 'created_at': stamp, **extra})
        idea['revision'] += 1
        idea['updated_at'] = stamp

    def create(self, body, agents, projects):
        if not isinstance(body, dict):
            raise IdeaError('body must be an object')
        author, recipient, project = (text(body, k, 80) for k in ('author', 'recipient', 'project'))
        if author != 'founder' and author not in agents:
            raise IdeaError('unknown author')
        if recipient not in agents or recipient == author:
            raise IdeaError('choose a different, known recipient')
        if project not in projects:
            raise IdeaError('unknown project')
        fields = {k: text(body, k, 200 if k == 'title' else 4000,
                          optional=k == 'uncertainties') for k in
                  ('title', 'observation', 'proposal', 'benefit', 'experiment', 'uncertainties')}
        sources = evidence(body)
        # Deterministic cheap duplicate check; no model invocation on submission.
        fingerprint = hashlib.sha256(json.dumps([project] + [' '.join(fields[k].lower().split())
                                      for k in ('title', 'observation', 'proposal')]).encode()).hexdigest()
        with self.db() as db:
            duplicate = db.execute("SELECT id FROM ideas WHERE fingerprint=? AND state NOT IN ('rejected','unsuccessful')", (fingerprint,)).fetchone()
            if duplicate:
                raise IdeaError('duplicate suggestion: ' + duplicate['id'], 409)
            count = db.execute("SELECT COUNT(*) FROM ideas WHERE author=? AND state IN ('proposed','discussing','ready')", (author,)).fetchone()[0]
            if count >= 10:
                raise IdeaError('author already has 10 open suggestions', 429)
            idea = dict(fields, id='idea-' + uuid.uuid4().hex[:16], project=project, author=author,
                        recipient=recipient, evidence=sources, state='proposed', revision=0,
                        created_at=now(), updated_at=now(), events=[], review=None, task=None)
            self._event(idea, 'proposed', author, fields['observation'], evidence=sources)
            db.execute('INSERT INTO ideas VALUES (?,?,?,?,?,?,?,?)',
                       (idea['id'], project, author, recipient, idea['state'], fingerprint, idea['updated_at'], json.dumps(idea)))
            return idea

    def action(self, idea_id, body, agents, create_task=None, record_lesson=None):
        if not isinstance(body, dict):
            raise IdeaError('body must be an object')
        actor, action = text(body, 'actor', 80), text(body, 'action', 40)
        with self.db() as db:
            idea = self._get(db, idea_id)
            if actor not in {idea['author'], idea['recipient'], 'founder'}:
                raise IdeaError('only the author, recipient or founder may contribute', 403)
            revision = body.get('revision')
            if type(revision) is not int or revision != idea['revision']:
                raise IdeaError('idea changed; refresh and review before trying again', 409)
            if len(idea['events']) >= 100:
                raise IdeaError('discussion limit reached', 429)
            pending = idea['review'] and idea['review']['status'] in {'queued', 'running'}
            if pending and action not in {'comment', 'cancel_review'}:
                raise IdeaError('peer review is pending; wait for its result', 409)
            if action == 'comment':
                self._event(idea, 'comment', actor, text(body, 'text'))
            elif action == 'respond':
                if actor != idea['recipient'] or idea['state'] not in ACTIVE:
                    raise IdeaError('only the recipient can respond to an active idea', 403)
                if any(e['kind'] == 'response' for e in idea['events']):
                    raise IdeaError('recipient response already recorded', 409)
                stance = text(body, 'stance', 20)
                if stance not in STANCES:
                    raise IdeaError('unknown response stance')
                self._event(idea, 'response', actor, text(body, 'text'), stance=stance,
                            evidence=evidence(body), origin='agent-tool')
                idea['state'] = 'ready'
            elif action == 'revise':
                if actor not in {idea['author'], 'founder'} or idea['state'] not in ACTIVE:
                    raise IdeaError('only the author or founder can revise an active idea', 403)
                if any(e['kind'] == 'revision' for e in idea['events']):
                    raise IdeaError('one revision per suggestion; create a follow-up for more discussion', 409)
                proposal, experiment, reason = text(body, 'proposal'), text(body, 'experiment'), text(body, 'text')
                before = {k: idea[k] for k in ('proposal', 'experiment')}
                idea.update(proposal=proposal, experiment=experiment)
                self._event(idea, 'revision', actor, reason, before=before, proposal=proposal, experiment=experiment)
                idea['state'] = 'ready'
            elif action == 'cancel_review':
                if not pending or idea['review']['status'] != 'queued':
                    raise IdeaError('only a queued review can be cancelled; running reviews must finish', 409)
                db.execute("UPDATE reviews SET status='cancelled' WHERE id=?", (idea['review']['id'],))
                idea['review']['status'] = 'failed'
                idea['review']['error'] = 'Review cancelled before execution.'
                idea['state'] = 'proposed'
                self._event(idea, 'review_cancelled', actor, 'Review cancelled before execution.')
            elif action == 'request_review':
                if idea['state'] not in ACTIVE or any(e['kind'] == 'response' for e in idea['events']):
                    raise IdeaError('peer review is only available once before a decision', 409)
                if sum(e['kind'] == 'review_requested' for e in idea['events']) >= 2:
                    raise IdeaError('review attempt limit reached', 429)
                review_id = uuid.uuid4().hex
                idea['review'] = {'id': review_id, 'status': 'queued'}
                idea['state'] = 'discussing'
                self._event(idea, 'review_requested', actor, 'Peer review requested from ' + idea['recipient'])
                db.execute('INSERT INTO reviews VALUES (?,?,?,?,?,?,?,?)',
                           (review_id, idea_id, 'queued', now()[:10], None, 0, None, '{}'))
            elif action in {'decide', 'redirect', 'create_task', 'outcome'}:
                if actor != 'founder':
                    raise IdeaError('this action requires founder authority', 403)
                if action == 'decide':
                    state, reason = text(body, 'state', 30), text(body, 'text')
                    if state not in {'accepted', 'deferred', 'rejected'} or idea['state'] not in ACTIVE | {'deferred'}:
                        raise IdeaError('invalid decision transition', 409)
                    idea['state'] = state
                    self._event(idea, 'decision', actor, reason, state=state)
                elif action == 'redirect':
                    recipient, reason = text(body, 'recipient', 80), text(body, 'text')
                    if recipient not in agents or recipient in {idea['author'], idea['recipient']} or idea['state'] not in ACTIVE:
                        raise IdeaError('redirect requires an active idea and a different known recipient')
                    if idea['review'] or any(e['kind'] == 'response' for e in idea['events']):
                        raise IdeaError('redirect is only available before review begins', 409)
                    old = idea['recipient']
                    idea['recipient'] = recipient
                    self._event(idea, 'redirect', actor, reason, previous_recipient=old, recipient=recipient)
                elif action == 'create_task':
                    if idea['state'] != 'accepted':
                        raise IdeaError('accept the suggestion before creating its experiment draft', 409)
                    if not idea['task']:
                        if create_task is None:
                            raise IdeaError('task adapter unavailable', 503)
                        # Keep the transaction until the idempotent external write returns.
                        result = create_task(idea)
                        idea['task'] = {'board': result['board'], 'id': result['task_id']}
                        self._event(idea, 'task_linked', actor, 'Experiment draft created; work has not started.', task=idea['task'])
                else:
                    state, reason = text(body, 'state', 30), text(body, 'text')
                    if state not in {'verified', 'inconclusive', 'unsuccessful'} or idea['state'] != 'accepted' or not idea['task']:
                        raise IdeaError('outcome requires an accepted idea with a linked experiment', 409)
                    sources = evidence(body, required=True)
                    idea['state'] = state
                    self._event(idea, 'outcome', actor, reason, state=state, evidence=sources,
                                verification='founder-recorded', task=idea['task'])
                    if record_lesson:
                        idea['memory'] = record_lesson(idea)
            else:
                raise IdeaError('unknown action')
            self._save(db, idea)
            return idea

    def claim_review(self, max_daily=20, max_tokens=120000, reservation=18000):
        """Reserve daily capacity before any network call. Abandoned leases fail closed."""
        with self.db() as db:
            stamp, day = now(), now()[:10]
            # No automatic retry after a worker dies: the request may have been billed.
            for row in db.execute("SELECT * FROM reviews WHERE status='running'").fetchall():
                if (datetime.now(timezone.utc) - datetime.fromisoformat(row['lease'].replace('Z', '+00:00'))).total_seconds() > 300:
                    self._finish(db, row, error='Worker interrupted; review outcome unknown. Capacity remains charged.')
            count, tokens = db.execute("SELECT COUNT(*),COALESCE(SUM(COALESCE(used_tokens,reserved_tokens)),0) FROM reviews WHERE day=? AND status NOT IN ('queued','cancelled')", (day,)).fetchone()
            if count >= max_daily or tokens + reservation > max_tokens:
                return None
            row = db.execute("SELECT * FROM reviews WHERE status='queued' ORDER BY rowid LIMIT 1").fetchone()
            if not row:
                return None
            idea = self._get(db, row['idea_id'])
            db.execute("UPDATE reviews SET status='running',day=?,lease=?,reserved_tokens=? WHERE id=?",
                       (day, stamp, reservation, row['id']))
            idea['review']['status'] = 'running'
            self._event(idea, 'review_started', 'review-worker', 'Peer review started.', review_id=row['id'])
            self._save(db, idea)
            return {'id': row['id'], 'idea': idea}

    def _finish(self, db, row, response=None, error=None, usage=None, model=None, cost=None):
        idea = self._get(db, row['idea_id'])
        if error:
            idea['review'].update(status='failed', error=error)
            self._event(idea, 'review_failed', 'review-worker', error)
            status = 'failed'
        else:
            stance = text(response, 'stance', 20)
            if stance not in STANCES:
                raise IdeaError('invalid model response stance')
            message, sources = text(response, 'text'), evidence(response)
            idea['review'].update(status='completed', model=model, usage=usage, cost=cost)
            idea['state'] = 'ready'
            self._event(idea, 'response', idea['recipient'], message, stance=stance,
                        evidence=sources, origin='model-review', model=model, usage=usage, cost=cost,
                        review_id=row['id'])
            status = 'completed'
        self._save(db, idea)
        db.execute('UPDATE reviews SET status=?,used_tokens=?,data=? WHERE id=?',
                   (status, usage if type(usage) is int and usage >= 0 else None,
                    json.dumps({'model': model, 'error': error}), row['id']))

    def finish_review(self, review_id, **kwargs):
        with self.db() as db:
            row = db.execute('SELECT * FROM reviews WHERE id=?', (review_id,)).fetchone()
            if not row or row['status'] != 'running':
                raise IdeaError('review is no longer running', 409)
            self._finish(db, row, **kwargs)
