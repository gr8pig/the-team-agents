"""Proposal lifecycle, scoped credentials, concurrency, bounded worker and real MCP transport."""
import concurrent.futures
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from collectors import Config
from office_ideas import IdeaError, IdeaStore
from team_api import App, build_tcp

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location('review_worker', ROOT / 'scripts/office-idea-review.py')
worker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(worker)

AGENTS = {'harbor', 'ledger', 'research'}
PROJECTS = {'harbor', 'ledger'}
DIRECTORY = {'agents': [{'id': a, 'description': 'Specialist: ' + a} for a in AGENTS],
             'projects': [{'id': p, 'name': p} for p in PROJECTS]}


def proposal(**extra):
    return dict(author='harbor', recipient='ledger', project='harbor',
                title='Compare reconciliation identifiers', observation='Duplicate import records',
                proposal='Check identifier stability before reuse', benefit='Reduce duplicate records',
                experiment='Inspect ten source records and document identifier coverage',
                uncertainties='Unknown source stability', evidence=['task:harbor/inspection'], **extra)


class IdeasTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = IdeaStore(Path(self.tmp.name) / 'ideas.sqlite3')
        self.idea = self.store.create(proposal(), AGENTS, PROJECTS)

    def act(self, action, actor='founder', **kwargs):
        self.idea = self.store.action(self.idea['id'], dict(action=action, actor=actor,
                           revision=self.idea['revision'], **kwargs), AGENTS,
                           create_task=lambda i: {'board': i['project'], 'task_id': 't_experiment'})
        return self.idea

    def test_complete_peer_exchange_experiment_and_outcome(self):
        self.act('respond', actor='ledger', stance='challenge', text='Our pattern needs stable IDs.', evidence=['task:harbor/inspection'])
        self.assertEqual(self.idea['state'], 'ready')
        self.act('revise', actor='harbor', text='Narrow the experiment', proposal='Verify stable upstream identifiers.', experiment='Inspect identifier completeness in ten records.')
        self.assertIn('before', self.idea['events'][-1])
        self.act('decide', state='accepted', text='Worth testing')
        self.act('create_task')
        self.assertEqual(self.idea['task']['id'], 't_experiment')
        self.act('outcome', state='verified', text='Ten records each had stable identifiers.', evidence=['run:harbor/t_experiment/report'])
        self.assertEqual(self.idea['events'][-1]['verification'], 'founder-recorded')
        self.assertEqual(self.store.get(self.idea['id']), self.idea)

    def test_duplicate_open_cap_unknown_identity_and_bad_sources(self):
        with self.assertRaises(IdeaError):
            self.store.create(proposal(), AGENTS, PROJECTS)
        for field, value in [('author', 'stranger'), ('recipient', 'stranger'), ('project', 'missing'), ('evidence', [None])]:
            body = proposal()
            body[field] = value
            with self.subTest(field=field), self.assertRaises(IdeaError):
                self.store.create(body, AGENTS, PROJECTS)
        for n in range(9):
            body = proposal()
            body['title'] += str(n)
            self.store.create(body, AGENTS, PROJECTS)
        body['title'] += 'extra'
        with self.assertRaises(IdeaError) as caught:
            self.store.create(body, AGENTS, PROJECTS)
        self.assertEqual(caught.exception.status, 429)

    def test_revision_race_has_exactly_one_winner(self):
        data = {'action': 'comment', 'actor': 'founder', 'revision': self.idea['revision'], 'text': 'Review this'}
        def attempt(_):
            try:
                self.store.action(self.idea['id'], data, AGENTS)
                return 200
            except IdeaError as exc:
                return exc.status
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            self.assertEqual(sorted(pool.map(attempt, range(2))), [200, 409])

    def test_agents_cannot_decide_or_execute_and_outcome_needs_evidence(self):
        for action in ('decide', 'create_task', 'outcome'):
            with self.subTest(action=action), self.assertRaises(IdeaError) as caught:
                self.act(action, actor='harbor', state='accepted', text='I approve')
            self.assertEqual(caught.exception.status, 403)
        self.act('decide', state='accepted', text='Proceed to draft')
        self.act('create_task')
        with self.assertRaises(IdeaError):
            self.act('outcome', state='verified', text='It works')

    def test_draft_link_is_idempotent(self):
        self.act('decide', state='accepted', text='Test it')
        count = []
        def create(i):
            count.append(i['id'])
            return {'board': 'harbor', 'task_id': 't_test'}
        for _ in range(2):
            self.idea = self.store.action(self.idea['id'], {'actor': 'founder', 'action': 'create_task',
                'revision': self.idea['revision']}, AGENTS, create_task=create)
        self.assertEqual(len(count), 1)

    def queue(self):
        self.act('request_review', actor='harbor')

    def test_bounded_worker_records_real_model_response_and_usage(self):
        self.queue()
        requests = []
        def send(payload):
            requests.append(payload)
            return {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps({
                'stance': 'question', 'text': 'Are the identifiers stable?', 'evidence': ['task:harbor/inspection']})}}],
                'usage': {'total_tokens': 1100}}
        result = worker.run_review(self.store, DIRECTORY, 'fake', 'fixture-model', send=send)
        self.assertEqual(result['status'], 'completed')
        idea = self.store.get(self.idea['id'])
        self.assertEqual(idea['state'], 'ready')
        self.assertEqual(idea['events'][-1]['actor'], 'ledger')
        self.assertEqual(idea['events'][-1]['origin'], 'model-review')
        self.assertEqual(idea['review']['usage'], 1100)
        self.assertNotIn('tools', requests[0])
        self.assertEqual(worker.run_review(self.store, DIRECTORY, 'fake', 'fixture', send=send)['status'], 'idle')
        self.assertEqual(len(requests), 1)

    def test_failure_and_budget_exhaustion_never_auto_retry(self):
        self.queue()
        with patch.object(worker, 'urlopen') as send:
            result = worker.run_review(self.store, DIRECTORY, 'fake', 'fixture', max_tokens=1)
            self.assertEqual(result['status'], 'idle')
            send.assert_not_called()
        result = worker.run_review(self.store, DIRECTORY, 'fake', 'fixture', send=lambda _: (_ for _ in ()).throw(RuntimeError('secret')))
        self.assertEqual(result['status'], 'failed')
        idea = self.store.get(self.idea['id'])
        self.assertNotIn('secret', idea['review']['error'])
        self.assertEqual(worker.run_review(self.store, DIRECTORY, 'fake', 'fixture')['status'], 'idle')

    def test_pending_review_blocks_decision_and_competing_response(self):
        self.queue()
        for action, args in [('decide', {'state': 'accepted', 'text': 'Approve'}),
                             ('respond', {'stance': 'support', 'text': 'Agree'})]:
            with self.assertRaises(IdeaError) as caught:
                self.act(action, actor='ledger' if action == 'respond' else 'founder', **args)
            self.assertEqual(caught.exception.status, 409)

    def test_stale_lease_fails_and_charges_reserved_capacity(self):
        self.queue()
        job = self.store.claim_review(reservation=18000)
        with self.store.db() as db:
            db.execute("UPDATE reviews SET lease='2020-01-01T00:00:00Z' WHERE id=?", (job['id'],))
        self.assertIsNone(self.store.claim_review())
        idea = self.store.get(self.idea['id'])
        self.assertEqual(idea['review']['status'], 'failed')
        with self.store.db() as db:
            row = db.execute('SELECT reserved_tokens,used_tokens FROM reviews').fetchone()
            self.assertEqual(tuple(row), (18000, None))
        with self.assertRaises(IdeaError):
            self.store.finish_review(job['id'], error='late')

    def test_worker_rejects_invented_evidence(self):
        self.queue()
        result = worker.run_review(self.store, DIRECTORY, 'fake', 'fixture', send=lambda _: {
            'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps({
                'stance': 'support', 'text': 'Claim', 'evidence': ['fabricated report']})}}]})
        self.assertEqual(result['status'], 'failed')
        self.assertFalse(any(e['kind'] == 'response' for e in self.store.get(self.idea['id'])['events']))

    def test_cancel_queued_review_unblocks_and_never_spends(self):
        self.queue()
        self.act('cancel_review', actor='harbor')
        self.assertIsNone(self.store.claim_review())
        self.act('respond', actor='ledger', stance='challenge', text='Check assumptions.')
        self.assertEqual(self.idea['state'], 'ready')

    def budget_files(self, daily=1):
        config = Path(self.tmp.name) / 'budget.json'
        value = json.loads((ROOT / 'policies/budgets.json').read_text())
        value['daily_usd'] = daily
        config.write_text(json.dumps(value))
        ledger = Path(self.tmp.name) / 'ledger.json'
        ledger.write_text('{"version":1,"entries":{}}')
        return str(config), str(ledger), str(ROOT / 'policies/pricing.json')

    def test_shared_monetary_budget_refuses_before_network(self):
        self.queue()
        paths = self.budget_files(daily=0)
        calls = []
        result = worker.run_review(self.store, DIRECTORY, 'fake', 'deepseek-v4-flash',
                    send=lambda p: calls.append(p), budget_paths=paths)
        self.assertEqual(result['status'], 'failed')
        self.assertEqual(calls, [])

    def test_shared_monetary_budget_settles_usage_and_keeps_unknown_spend(self):
        self.queue()
        paths = self.budget_files()
        response = {'choices': [{'finish_reason': 'stop', 'message': {'content': json.dumps({
                    'stance': 'challenge', 'text': 'Inspect IDs first.', 'evidence': []})}}],
                    'usage': {'total_tokens': 200, 'prompt_tokens': 150, 'completion_tokens': 50}}
        result = worker.run_review(self.store, DIRECTORY, 'fake', 'deepseek-v4-flash',
                    send=lambda p: response, budget_paths=paths)
        self.assertEqual(result['status'], 'completed')
        entry = next(iter(json.loads(Path(paths[1]).read_text())['entries'].values()))
        self.assertEqual(entry['status'], 'settled')
        self.assertGreater(entry['amount_usd'], 0)
        self.assertLess(entry['amount_usd'], entry['reserved_usd'])
        self.assertEqual(self.store.get(self.idea['id'])['review']['cost']['status'], 'estimated')



class IdeaApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.app = App(Config(root=self.tmp.name, token='owner-secret', port=0))
        self.directory_patch = patch.object(self.app, 'idea_directory', return_value=DIRECTORY)
        self.directory_patch.start()
        self.addCleanup(self.directory_patch.stop)

    def test_routes_prefixes_and_authenticated_attribution(self):
        body = proposal()
        status, _ = self.app.dispatch('POST', '/office/ideas', {}, body)
        self.assertEqual(status, 403)
        status, payload = self.app.dispatch('POST', '/api/team/office/ideas', {}, body, principal='harbor')
        self.assertEqual(status, 201)
        idea = payload['idea']
        for prefix in ('', '/api/team', '/api/v1'):
            status, payload = self.app.dispatch('GET', prefix + '/office/ideas', {}, None, principal='ledger')
            self.assertEqual(len(payload['ideas']), 1)
        self.assertEqual(self.app.dispatch('GET', '/office/ideas/' + idea['id'], {}, None, principal='research')[0], 403)
        status, _ = self.app.dispatch('POST', '/office/ideas/' + idea['id'] + '/actions', {},
                     {'actor': 'founder', 'action': 'decide', 'state': 'accepted', 'text': 'Approve', 'revision': 1}, principal='ledger')
        self.assertEqual(status, 403)

    def test_experiment_is_blocked_idempotent_and_lesson_is_sourced(self):
        body = proposal()
        body['author'] = 'founder'
        idea = self.app.dispatch('POST', '/office/ideas', {}, body)[1]['idea']
        path = '/office/ideas/' + idea['id'] + '/actions'
        def act(action, **extra):
            nonlocal idea
            status, payload = self.app.dispatch('POST', path, {}, dict(actor='founder',
                  action=action, revision=idea['revision'], **extra))
            self.assertEqual(status, 200, payload)
            idea = payload['idea']
        act('decide', state='accepted', text='Test the hypothesis')
        with patch.object(self.app, '_idea_experiment_task', return_value={
                'board': 'harbor', 'task_id': 't_test'}) as create:
            act('create_task')
            act('create_task')
            self.assertEqual(create.call_count, 1)
        with patch('collectors.projects_registry', return_value=[{'id': 'harbor',
                    'profile': 'harbor', 'board': 'harbor'}]):
            act('outcome', state='inconclusive', text='Source identifiers were incomplete.',
                evidence=['report:source-identifiers'])
        memory = self.app.office_memory_store.get_worker_memory('harbor')
        self.assertEqual(memory['long_term']['items'][0]['source'], idea['id'])
        self.assertEqual(memory['long_term']['items'][0]['outcome'], 'inconclusive')
        self.app.office_memory_store.record_idea_outcome(idea, 'harbor')
        self.assertEqual(len(self.app.office_memory_store.get_worker_memory('harbor')['long_term']['items']), 1)
        self.assertEqual(idea['memory']['status'], 'local')

    def test_native_create_uses_held_state_and_deterministic_key(self):
        idea = self.app.idea_store.create(proposal(), AGENTS, PROJECTS)
        with patch('collectors.projects_registry', return_value=[{'id': 'harbor',
                'profile': 'harbor', 'board': 'harbor'}]), patch.object(
                self.app.env, 'run_cmd', return_value=(0, '{"task_id":"t_native"}', '')) as command:
            result = self.app._idea_experiment_task(idea)
        argv = command.call_args.args[0]
        self.assertEqual(argv[argv.index('--initial-status') + 1], 'blocked')
        self.assertEqual(argv[argv.index('--idempotency-key') + 1], 'office-' + idea['id'])
        self.assertEqual(argv[argv.index('--assignee') + 1], 'harbor')
        self.assertEqual(result['status'], 'blocked')

    def test_scoped_mcp_tools_over_real_http(self):
        path = Path(self.app.cfg.idea_agent_tokens)
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps({'harbor': 'agent-secret'}))
        token_file = Path(self.tmp.name) / 'profile-token'
        token_file.write_text('agent-secret')
        server = build_tcp(self.app.cfg, self.app)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        env = dict(os.environ, TEAM_IDEAS_PROFILE='harbor', TEAM_IDEAS_TOKEN_FILE=str(token_file),
                   TEAM_IDEAS_URL='http://127.0.0.1:' + str(server.server_port))
        lines = [
            {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {'protocolVersion': '2024-11-05'}},
            {'jsonrpc': '2.0', 'id': 2, 'method': 'tools/list'},
            {'jsonrpc': '2.0', 'id': 3, 'method': 'tools/call', 'params': {'name': 'suggest_idea', 'arguments': proposal()}},
            {'jsonrpc': '2.0', 'id': 4, 'method': 'tools/call', 'params': {'name': 'list_idea_inbox', 'arguments': {}}},
        ]
        result = subprocess.run([sys.executable, str(ROOT / 'scripts/office-ideas-tools.py'), '--mcp'],
                 input='\n'.join(json.dumps(line) for line in lines) + '\n', text=True, capture_output=True, env=env, timeout=10)
        self.assertEqual(result.returncode, 0, result.stderr)
        replies = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(len(replies[1]['result']['tools']), 7)
        self.assertFalse(replies[2]['result']['isError'])
        inbox = json.loads(replies[3]['result']['content'][0]['text'])
        self.assertEqual(inbox['ideas'][0]['author'], 'harbor')
        from urllib.request import Request, urlopen
        from urllib.error import HTTPError
        for route in ('/tasks', '/office/memory', '/budgets'):
            with self.subTest(route=route), self.assertRaises(HTTPError) as caught:
                urlopen(Request(env['TEAM_IDEAS_URL'] + route, headers={'Authorization': 'Bearer agent-secret'}))
            self.assertEqual(caught.exception.code, 401)
            caught.exception.close()


if __name__ == '__main__':
    unittest.main()
