import React, { useEffect, useId, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import {
  AlertTriangle,
  ArrowUpRight,
  CheckCircle2,
  ChevronLeft,
  ClipboardList,
  CornerUpRight,
  Eye,
  FlaskConical,
  Lightbulb,
  MessageSquare,
  Pencil,
  Plus,
  RefreshCw,
  Send,
  User,
} from 'lucide-react';
import {
  createIdea,
  ideaAction,
  useIdea,
  useIdeasDirectory,
  useIdeasList,
  type Idea,
  type IdeaAction,
  type IdeaAgent,
  type IdeaProject,
} from './office-ideas-api';
import { Sheet, fmtRelative, fmtStamp } from './common';
import './office-ideas.css';

const FOUNDER = 'founder';

function parseEvidence(text: string): string[] {
  return text.split('\n').map((s) => s.trim()).filter(Boolean);
}

function agentLabel(id: string, agents: IdeaAgent[]): string {
  return agents.find((a) => a.id === id)?.label ?? id;
}

function projectName(id: string, projects: IdeaProject[]): string {
  return projects.find((p) => p.id === id)?.name ?? id;
}

export interface OfficeIdeasProps {
  /** A worker inbox/sent view: `GET /office/ideas?profile=X`. */
  profile?: string;
  /** A project (floor) view: `GET /office/ideas?project=X`. */
  project?: string;
  demo?: boolean;
  /** Header controls injected by the caller (e.g. the floor/company scope buttons). */
  scope?: React.ReactNode;
}

export function OfficeIdeas({ profile, project, demo = false, scope }: OfficeIdeasProps) {
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [composing, setComposing] = useState(false);
  const [inbox, setInbox] = useState<'all' | 'incoming' | 'sent'>('all');

  const directory = useIdeasDirectory(demo);
  const list = useIdeasList({ profile, project }, demo);
  const detail = useIdea(selectedId, demo);

  const dirOk = directory.data?.payload?.ok === true;
  const agents: IdeaAgent[] = dirOk ? directory.data!.payload!.agents : [];
  const projects: IdeaProject[] = dirOk ? directory.data!.payload!.projects : [];
  const dirError = directory.data?.error ?? (!dirOk ? directory.data?.payload?.error ?? null : null);

  const listOk = list.data?.payload?.ok === true;
  const ideas: Idea[] = listOk ? list.data!.payload!.ideas : [];
  const listError = list.data?.error ?? (!listOk ? list.data?.payload?.error ?? null : null);

  const detailOk = detail.data?.payload?.ok === true;
  const selected: Idea | null = detailOk ? detail.data!.payload!.idea : null;
  const detailError = detail.data?.error ?? (!detailOk ? detail.data?.payload?.error ?? null : null);

  const filtered = !profile || inbox === 'all' ? ideas : ideas.filter(
    (i) => inbox === 'incoming' ? i.recipient === profile : i.author === profile);

  if (demo) return <DemoPanel />;

  return (
    <div className="office-ideas">
      <header className="office-ideas-head">
        <div className="office-ideas-title">
          <span className="office-kicker"><Lightbulb size={11} /> THE OFFICE</span>
          <h2>Ideas</h2>
        </div>
        <div className="office-ideas-head-actions">
          {scope}
          <button type="button" className="office-ideas-new" onClick={() => setComposing(true)}>
            <Plus size={13} /> New idea
          </button>
        </div>
      </header>

      {profile ? (
        <div className="office-ideas-filter" role="group" aria-label="Idea inbox filter">
          <button type="button" aria-pressed={inbox === 'all'} onClick={() => setInbox('all')}>All</button>
          <button type="button" aria-pressed={inbox === 'incoming'} onClick={() => setInbox('incoming')}>Incoming</button>
          <button type="button" aria-pressed={inbox === 'sent'} onClick={() => setInbox('sent')}>Sent</button>
        </div>
      ) : null}

      <div className="office-ideas-body">
        <div className="office-ideas-list">
          {list.isLoading ? (
            <p className="office-muted">Loading ideas…</p>
          ) : listError ? (
            <FeedError message={listError} onRetry={() => list.refetch()} />
          ) : filtered.length === 0 ? (
            <div className="office-ideas-empty">
              <span>✦</span>
              <p>{inbox === 'sent' ? 'Nothing sent from here yet.' : inbox === 'incoming' ? 'Nothing addressed here yet.' : 'No ideas yet.'}</p>
              <button type="button" className="office-ideas-new" onClick={() => setComposing(true)}>Write the first idea</button>
            </div>
          ) : (
            filtered.map((idea) => (
              <IdeaCard
                key={idea.id}
                idea={idea}
                agents={agents}
                projects={projects}
                active={idea.id === selectedId}
                onSelect={() => setSelectedId(idea.id)}
              />
            ))
          )}
        </div>

        <div className={`office-ideas-detail ${selectedId ? 'has-selection' : ''}`}>
          {selectedId ? (
            detail.isLoading ? (
              <p className="office-muted">Loading idea…</p>
            ) : detailError ? (
              <FeedError message={detailError} onRetry={() => detail.refetch()} />
            ) : selected ? (
              <IdeaDetail
                key={selected.id}
                idea={selected}
                agents={agents}
                projects={projects}
                onBack={() => setSelectedId(null)}
              />
            ) : (
              <p className="office-muted">This idea could not be found.</p>
            )
          ) : (
            <p className="office-muted">Select an idea to read its discussion and route it.</p>
          )}
        </div>
      </div>

      <IdeaComposer
        open={composing}
        agents={agents}
        projects={projects}
        dirError={dirError}
        defaultRecipient={profile}
        defaultProject={project ?? agents.find((a) => a.id === profile)?.project ?? undefined}
        onClose={() => setComposing(false)}
        onCreated={(id) => {
          setComposing(false);
          setSelectedId(id);
          list.refetch();
        }}
      />
    </div>
  );
}

function DemoPanel() {
  return (
    <div className="office-ideas">
      <header className="office-ideas-head">
        <div className="office-ideas-title">
          <span className="office-kicker"><Lightbulb size={11} /> THE OFFICE</span>
          <h2>Ideas</h2>
        </div>
      </header>
      <div className="office-ideas-demo">
        <span>✦</span>
        <p>Sample office · no ideas are invented here. Connect your team to read and route real ideas between agents and projects.</p>
      </div>
    </div>
  );
}

function FeedError({ message, onRetry }: { message: string; onRetry: () => void }) {
  return (
    <div className="office-ideas-error" role="alert">
      <AlertTriangle size={14} />
      <p>{message}</p>
      <button type="button" onClick={onRetry}><RefreshCw size={12} /> Retry</button>
    </div>
  );
}

function IdeaCard({
  idea,
  agents,
  projects,
  active,
  onSelect,
}: {
  idea: Idea;
  agents: IdeaAgent[];
  projects: IdeaProject[];
  active: boolean;
  onSelect: () => void;
}) {
  return (
    <button type="button" className={`office-idea-card ${active ? 'is-active' : ''}`} onClick={onSelect} aria-pressed={active}>
      <div className="office-idea-card-top">
        <span className={`office-idea-state is-${idea.state}`}>{idea.state}</span>
        {idea.review?.status === 'running' || idea.review?.status === 'queued' ? (
          <span className="office-idea-review-flag" title="Peer review in progress"><Eye size={11} /></span>
        ) : null}
      </div>
      <strong className="office-idea-card-title">{idea.title}</strong>
      <span className="office-idea-card-meta">{agentLabel(idea.recipient, agents)} · {projectName(idea.project, projects)}</span>
      <time className="office-idea-card-time">{fmtRelative(idea.updated_at)}</time>
    </button>
  );
}

function IdeaDetail({
  idea,
  agents,
  projects,
  onBack,
}: {
  idea: Idea;
  agents: IdeaAgent[];
  projects: IdeaProject[];
  onBack: () => void;
}) {
  const qc = useQueryClient();
  const refresh = () => qc.invalidateQueries({ queryKey: ['team', 'office-ideas'] });

  const [open, setOpen] = useState<null | 'comment' | 'decide' | 'revise' | 'redirect' | 'outcome'>(null);
  const [busy, setBusy] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);

  const [commentText, setCommentText] = useState('');
  const [decideState, setDecideState] = useState<'accepted' | 'deferred' | 'rejected' | ''>('');
  const [decideText, setDecideText] = useState('');
  const [reviseProposal, setReviseProposal] = useState(idea.proposal);
  const [reviseExperiment, setReviseExperiment] = useState(idea.experiment);
  const [reviseText, setReviseText] = useState('');
  const [redirectRecipient, setRedirectRecipient] = useState('');
  const [redirectText, setRedirectText] = useState('');
  const [outcomeState, setOutcomeState] = useState<'verified' | 'inconclusive' | 'unsuccessful' | ''>('');
  const [outcomeText, setOutcomeText] = useState('');
  const [outcomeEvidence, setOutcomeEvidence] = useState('');

  async function submit(action: IdeaAction, reset: () => void) {
    setBusy(true);
    setFormError(null);
    const res = await ideaAction(idea.id, idea.revision, action);
    setBusy(false);
    if (res.status === 409) {
      setFormError(`${res.error ?? 'The idea changed.'} Your text is kept below; review the refreshed idea before retrying.`);
      refresh();
      return;
    }
    if (res.error != null || res.payload?.ok !== true) {
      setFormError(res.error ?? 'The action could not be saved.');
      return;
    }
    reset();
    setOpen(null);
    refresh();
  }

  async function quickAction(action: IdeaAction) {
    setBusy(true);
    setFormError(null);
    const res = await ideaAction(idea.id, idea.revision, action);
    setBusy(false);
    if (res.status === 409) {
      setFormError(res.error ?? 'The idea changed. Refresh the discussion before retrying.');
      refresh();
      return;
    }
    if (res.error != null || res.payload?.ok !== true) {
      setFormError(res.error ?? 'The action could not be saved.');
      return;
    }
    refresh();
  }

  const controlsDisabled = idea.review?.status === 'queued' || idea.review?.status === 'running';
  const active = ['proposed', 'discussing', 'ready'].includes(idea.state);
  const responded = idea.events.some((e) => e.kind === 'response');
  const revised = idea.events.some((e) => e.kind === 'revision');
  const attempts = idea.events.filter((e) => e.kind === 'review_requested').length;

  return (
    <article className="office-idea-detail" aria-label={`Idea: ${idea.title}`}>
      <button type="button" className="office-ideas-back" onClick={onBack}>
        <ChevronLeft size={13} /> Back to list
      </button>

      <header className="office-idea-detail-head">
        <div>
          <span className={`office-idea-state is-${idea.state}`}>{idea.state}</span>
          <span className="office-idea-revision">rev {idea.revision}</span>
        </div>
        <h3>{idea.title}</h3>
        <p className="office-idea-detail-meta">
          <span><User size={11} /> {agentLabel(idea.author, agents)} → {agentLabel(idea.recipient, agents)}</span>
          <span>·</span>
          <span>{projectName(idea.project, projects)}</span>
          <span>·</span>
          <time>{fmtStamp(idea.created_at)}</time>
        </p>
      </header>

      {idea.review ? (
        <div className={`office-idea-review is-${idea.review.status}`} role="status">
          {idea.review.status === 'queued' ? 'Peer review queued — waiting for a worker.' :
           idea.review.status === 'running' ? 'Peer review running — no agent has answered yet.' :
           idea.review.status === 'completed' ? 'Peer review completed.' :
           'Peer review failed.'}
          {idea.review.error ? <span>{idea.review.error}</span> : null}
        </div>
      ) : null}

      {idea.review?.status === 'queued' ? (
        <button type="button" className="office-button" disabled={busy} onClick={() => quickAction({ action: 'cancel_review' })}>Cancel queued review</button>
      ) : null}

      <dl className="office-idea-fields">
        <Field term="Observation">{idea.observation}</Field>
        <Field term="Proposal">{idea.proposal}</Field>
        <Field term="Benefit">{idea.benefit}</Field>
        <Field term="Experiment">{idea.experiment}</Field>
        {idea.uncertainties ? <Field term="Uncertainties">{idea.uncertainties}</Field> : null}
      </dl>

      {idea.evidence.length ? (
        <section className="office-idea-evidence" aria-label="Source evidence">
          <h4>Source evidence</h4>
          <ul>{idea.evidence.map((e, i) => <li key={i}>{e}</li>)}</ul>
        </section>
      ) : null}

      {idea.task ? (
        <Link className="office-idea-task-link" to={`/tasks?${new URLSearchParams({ board: idea.task.board, task: idea.task.id })}`}>
          <ClipboardList size={13} /> Open experiment draft <ArrowUpRight size={13} />
        </Link>
      ) : null}

      <section className="office-idea-events" aria-label="Discussion and objections">
        <h4>Discussion</h4>
        {idea.events.length === 0 ? (
          <p className="office-muted">No discussion recorded yet.</p>
        ) : (
          idea.events.map((ev) => (
            <article key={ev.id} className={`office-idea-event ${ev.actor === FOUNDER ? 'is-founder' : ''}`}>
              <div className="office-idea-event-head">
                <strong>{ev.actor === FOUNDER ? 'Founder' : ev.actor}</strong>
                <span className="office-idea-event-kind">{ev.kind.replaceAll('_', ' ')}</span>
                {ev.created_at ? <time>{fmtStamp(ev.created_at)}</time> : null}
              </div>
              {ev.text ? <p className="office-idea-event-text">{ev.text}</p> : null}
              {ev.origin === 'model-review' ? <p className="office-muted">Role-based model review · {String(ev.model ?? 'model unavailable')}</p> : null}
              {ev.verification === 'founder-recorded' ? <p className="office-muted">Outcome assessed by Founder</p> : null}
              {ev.stance ? <p className="office-idea-stance">Stance: {ev.stance}</p> : null}
              {ev.evidence?.length ? (
                <ul className="office-idea-event-evidence">{ev.evidence.map((e, i) => <li key={i}>{e}</li>)}</ul>
              ) : null}
            </article>
          ))
        )}
      </section>

      <section className="office-idea-controls" aria-label="Idea actions">
        <button type="button" disabled={busy} onClick={() => setOpen(open === 'comment' ? null : 'comment')}>
          <MessageSquare size={13} /> Comment
        </button>
        <button type="button" disabled={busy || controlsDisabled || !active || responded || attempts >= 2} onClick={() => quickAction({ action: 'request_review' })}>
          <Eye size={13} /> Request peer review
        </button>
        <button type="button" disabled={busy || controlsDisabled || !active || revised} onClick={() => setOpen(open === 'revise' ? null : 'revise')}>
          <Pencil size={13} /> Revise
        </button>
        <button type="button" disabled={busy || controlsDisabled || (!active && idea.state !== 'deferred')} onClick={() => setOpen(open === 'decide' ? null : 'decide')}>
          <CheckCircle2 size={13} /> Decide
        </button>
        <button type="button" disabled={busy || controlsDisabled || !active || !!idea.review || responded} onClick={() => setOpen(open === 'redirect' ? null : 'redirect')}>
          <CornerUpRight size={13} /> Redirect
        </button>
        {idea.state === 'accepted' ? (
          <button type="button" disabled={busy || !!idea.task} onClick={() => quickAction({ action: 'create_task' })}>
            <FlaskConical size={13} /> Create experiment draft
          </button>
        ) : null}
        {idea.task && idea.state === 'accepted' ? (
          <button type="button" disabled={busy} onClick={() => setOpen(open === 'outcome' ? null : 'outcome')}>
            <ClipboardList size={13} /> Record outcome
          </button>
        ) : null}
      </section>

      {formError ? <p className="office-idea-form-error" role="alert">{formError}</p> : null}

      {open === 'comment' ? (
        <ActionForm label="Comment" hint="Posted as founder." onSubmit={() => {
          if (!commentText.trim()) return;
          return submit({ action: 'comment', text: commentText.trim() }, () => setCommentText(''));
        }} busy={busy} submitLabel="Post comment" disabled={!commentText.trim()}>
          <FieldTextarea id="idea-comment" label="Comment text" value={commentText} onChange={setCommentText} placeholder="Add to the discussion or raise an objection…" />
        </ActionForm>
      ) : null}

      {open === 'decide' ? (
        <ActionForm label="Decision" hint="Record a founder decision with a reason." onSubmit={() => {
          if (!decideState || !decideText.trim()) return;
          return submit({ action: 'decide', state: decideState, text: decideText.trim() }, () => { setDecideState(''); setDecideText(''); });
        }} busy={busy} submitLabel={`Confirm ${decideState || 'decision'}`} disabled={!decideState || !decideText.trim()}>
          <div className="office-idea-choice-row" role="group" aria-label="Decision">
            {(['accepted', 'deferred', 'rejected'] as const).map((s) => (
              <button key={s} type="button" aria-pressed={decideState === s} className={decideState === s ? 'is-selected' : ''} onClick={() => setDecideState(s)}>
                {s === 'accepted' ? 'Accept idea' : s === 'deferred' ? 'Defer idea' : 'Reject idea'}
              </button>
            ))}
          </div>
          <FieldTextarea id="idea-decide-reason" label="Decision reason" value={decideText} onChange={setDecideText} placeholder="Reason for this decision…" />
        </ActionForm>
      ) : null}

      {open === 'revise' ? (
        <ActionForm label="Revise" hint="Update the proposal and experiment." onSubmit={() => {
          if (!reviseProposal.trim() || !reviseExperiment.trim() || !reviseText.trim()) return;
          return submit({ action: 'revise', proposal: reviseProposal.trim(), experiment: reviseExperiment.trim(), text: reviseText.trim() }, () => { setReviseText(''); setReviseProposal(idea.proposal); setReviseExperiment(idea.experiment); });
        }} busy={busy} submitLabel="Save revision" disabled={!reviseProposal.trim() || !reviseExperiment.trim() || !reviseText.trim()}>
          <FieldTextarea id="idea-revise-proposal" value={reviseProposal} onChange={setReviseProposal} label="Proposal" />
          <FieldTextarea id="idea-revise-experiment" value={reviseExperiment} onChange={setReviseExperiment} label="Experiment" />
          <FieldTextarea id="idea-revise-note" value={reviseText} onChange={setReviseText} label="Revision reason" placeholder="What changed…" />
        </ActionForm>
      ) : null}

      {open === 'redirect' ? (
        <ActionForm label="Redirect" hint="Send this idea to a different agent (cross-project allowed)." onSubmit={() => {
          if (!redirectRecipient || !redirectText.trim()) return;
          return submit({ action: 'redirect', recipient: redirectRecipient, text: redirectText.trim() }, () => { setRedirectRecipient(''); setRedirectText(''); });
        }} busy={busy} submitLabel="Redirect idea" disabled={!redirectRecipient || !redirectText.trim()}>
          <FieldSelect id="idea-redirect-recipient" label="New recipient" value={redirectRecipient} onChange={setRedirectRecipient} options={agents.filter((a) => a.id !== idea.author && a.id !== idea.recipient).map((a) => ({ value: a.id, label: `${a.label} · ${a.project ?? 'Company'}` }))} />
          <FieldTextarea id="idea-redirect-note" value={redirectText} onChange={setRedirectText} label="Redirect reason" placeholder="Reason for the new recipient…" />
        </ActionForm>
      ) : null}

      {open === 'outcome' ? (
        <ActionForm label="Record outcome" hint="Record your assessment and source evidence. A sourced lesson is saved in local office memory." onSubmit={() => {
          const ev = parseEvidence(outcomeEvidence);
          if (!outcomeState || !outcomeText.trim() || ev.length === 0) return;
          return submit({ action: 'outcome', state: outcomeState, text: outcomeText.trim(), evidence: ev }, () => { setOutcomeState(''); setOutcomeText(''); setOutcomeEvidence(''); });
        }} busy={busy} submitLabel="Record outcome" disabled={!outcomeState || !outcomeText.trim() || parseEvidence(outcomeEvidence).length === 0}>
          <div className="office-idea-choice-row" role="group" aria-label="Outcome">
            {(['verified', 'inconclusive', 'unsuccessful'] as const).map((s) => (
              <button key={s} type="button" aria-pressed={outcomeState === s} className={outcomeState === s ? 'is-selected' : ''} onClick={() => setOutcomeState(s)}>
                {s === 'verified' ? 'Verified' : s === 'inconclusive' ? 'Inconclusive' : 'Unsuccessful'}
              </button>
            ))}
          </div>
          <FieldTextarea id="idea-outcome-text" value={outcomeText} onChange={setOutcomeText} label="Result" placeholder="What did the experiment show…" />
          <FieldTextarea id="idea-outcome-evidence" value={outcomeEvidence} onChange={setOutcomeEvidence} label="Evidence (one source per line)" placeholder="One source per line…" />
        </ActionForm>
      ) : null}
    </article>
  );
}

function Field({ term, children }: { term: string; children: React.ReactNode }) {
  return (
    <div className="office-idea-field">
      <dt>{term}</dt>
      <dd>{children}</dd>
    </div>
  );
}

function FieldTextarea({ id, label, value, onChange, placeholder }: { id: string; label?: string; value: string; onChange: (v: string) => void; placeholder?: string }) {
  const uniqueId = `${id}-${useId()}`;
  return (
    <div className="office-ideas-field">
      <label htmlFor={uniqueId}>{label ?? placeholder ?? "Text"}</label>
      <textarea id={uniqueId} maxLength={4000} rows={label ? 3 : 2} value={value} placeholder={placeholder} onChange={(e) => onChange(e.target.value)} />
    </div>
  );
}

function FieldSelect({ id, label, value, onChange, options }: { id: string; label: string; value: string; onChange: (v: string) => void; options: { value: string; label: string }[] }) {
  const uniqueId = `${id}-${useId()}`;
  return (
    <div className="office-ideas-field">
      <label htmlFor={uniqueId}>{label}</label>
      <select id={uniqueId} value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">Choose…</option>
        {options.map((o) => <option key={o.value} value={o.value}>{o.label}</option>)}
      </select>
    </div>
  );
}

function ActionForm({ label, hint, children, onSubmit, busy, submitLabel, disabled }: {
  label: string;
  hint: string;
  children: React.ReactNode;
  onSubmit: () => void;
  busy: boolean;
  submitLabel: string;
  disabled: boolean;
}) {
  return (
    <form
      className="office-idea-action-form"
      onSubmit={(e) => { e.preventDefault(); onSubmit(); }}
    >
      <div className="office-idea-action-form-head">
        <strong>{label}</strong>
        <span>{hint}</span>
      </div>
      {children}
      <button type="submit" className="office-ideas-new" disabled={busy || disabled}>
        <Send size={12} /> {busy ? 'Saving…' : submitLabel}
      </button>
    </form>
  );
}

function IdeaComposer({
  open,
  agents,
  projects,
  dirError,
  defaultRecipient,
  defaultProject,
  onClose,
  onCreated,
}: {
  open: boolean;
  agents: IdeaAgent[];
  projects: IdeaProject[];
  dirError: string | null;
  defaultRecipient?: string;
  defaultProject?: string;
  onClose: () => void;
  onCreated: (id: string) => void;
}) {
  const [recipient, setRecipient] = useState(defaultRecipient ?? '');
  const [project, setProject] = useState(defaultProject ?? '');
  const [title, setTitle] = useState('');
  const [observation, setObservation] = useState('');
  const [proposal, setProposal] = useState('');
  const [benefit, setBenefit] = useState('');
  const [experiment, setExperiment] = useState('');
  const [uncertainties, setUncertainties] = useState('');
  const [evidence, setEvidence] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    setRecipient(defaultRecipient ?? '');
    setProject(defaultProject ?? '');
    setTitle(''); setObservation(''); setProposal(''); setBenefit(''); setExperiment('');
    setUncertainties(''); setEvidence(''); setError(null);
  }, [open, defaultRecipient, defaultProject]);

  const onRecipientChange = (value: string) => {
    setRecipient(value);
    if (!project || !defaultProject) {
      const agent = agents.find((a) => a.id === value);
      if (agent?.project) setProject(agent.project);
    }
  };

  const ready = recipient && project && title.trim() && observation.trim() && proposal.trim() && benefit.trim() && experiment.trim();

  const submit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!ready || busy) return;
    setBusy(true);
    setError(null);
    const res = await createIdea({
      author: FOUNDER,
      recipient,
      project,
      title: title.trim(),
      observation: observation.trim(),
      proposal: proposal.trim(),
      benefit: benefit.trim(),
      experiment: experiment.trim(),
      uncertainties: uncertainties.trim() || undefined,
      evidence: parseEvidence(evidence),
    });
    setBusy(false);
    if (res.error != null || res.payload?.ok !== true) {
      setError(res.error ?? 'The idea could not be created.');
      return;
    }
    onCreated(res.payload!.idea.id);
  };

  return (
    <Sheet open={open} title="New idea" onClose={onClose}>
      <form className="office-ideas-composer" onSubmit={submit} aria-label="New idea">
        <p className="office-muted">Ideas are authored by you (the founder) and routed to one agent.</p>
        {dirError ? <p className="office-idea-form-error" role="alert">The agent directory is unavailable, so a recipient cannot be chosen yet.</p> : null}

        <FieldSelect id="idea-recipient" label="Recipient (agent)" value={recipient} onChange={onRecipientChange} options={agents.map((a) => ({ value: a.id, label: `${a.label} · ${a.project ?? 'Company'}` }))} />
        <FieldSelect id="idea-project" label="Project" value={project} onChange={setProject} options={projects.map((p) => ({ value: p.id, label: p.name }))} />

        <label className="office-ideas-field" htmlFor="idea-title">
          <span>Title</span>
          <input id="idea-title" type="text" maxLength={200} value={title} onChange={(e) => setTitle(e.target.value)} placeholder="A one-line summary…" />
        </label>

        <FieldTextarea id="idea-observation" label="Observation" value={observation} onChange={setObservation} placeholder="What was observed…" />
        <FieldTextarea id="idea-proposal" label="Proposal" value={proposal} onChange={setProposal} placeholder="What to do about it…" />
        <FieldTextarea id="idea-benefit" label="Benefit" value={benefit} onChange={setBenefit} placeholder="Why it matters…" />
        <FieldTextarea id="idea-experiment" label="Experiment" value={experiment} onChange={setExperiment} placeholder="How to test it…" />
        <FieldTextarea id="idea-uncertainties" label="Uncertainties (optional)" value={uncertainties} onChange={setUncertainties} placeholder="Open questions or risks…" />
        <FieldTextarea id="idea-evidence" label="Source evidence (one per line)" value={evidence} onChange={setEvidence} placeholder="One source per line…" />

        {error ? <p className="office-idea-form-error" role="alert">{error}</p> : null}
        <button type="submit" className="office-ideas-new" disabled={!ready || busy || !!dirError}>
          <Send size={12} /> {busy ? 'Creating…' : 'Create idea'}
        </button>
      </form>
    </Sheet>
  );
}
