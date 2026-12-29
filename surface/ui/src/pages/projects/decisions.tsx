// Projects › one project › Decisions — the register of pending owner decisions
// and flags for that project (the decision register). Answers are
// RECORDED ONLY: this page never executes anything, flips a flag or clears a
// gate — it appends to an answer log the same way the kanban composer appends
// a task, and the register snapshot itself is read-only static JSON.
//
// Filters live in the URL (`useSearchParams`), same convention as
// Team › Reviews, so a filtered view is linkable and survives a refresh. The
// group-tab strip reuses `.team-subnav` / `.team-tab` from the project domain
// tabs rather than inventing a new nav idiom.
import React, { useState } from 'react';
import { Link, useParams, useSearchParams } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { ChevronRight } from 'lucide-react';
import { Badge, ErrorBox, OpsHeader, PanelCard, Skeleton, Stat } from '../../ui';
import {
  answerDecision,
  projectRow,
  useProjectDecisions,
  useTeamProject,
  type DecisionAnswer,
  type DecisionChoice,
  type DecisionItem,
} from '../../team-api';
import { CopyButton, DegradedNote, EmptyNote, fmtInt, fmtRelative, statusLabel, statusTone } from '../team/common';
import { useToast } from '../../toast';
import { countByGroup, domainOptions, filterDecisionItems, kindOptions, type DecisionFilters } from './decisions-filter';

const CHOICES: DecisionChoice[] = ['yes', 'no', 'rethink', 'upgrade'];

/** The UI helper text for each choice, verbatim from the shared contract. */
const CHOICE_HELP: Record<DecisionChoice, string> = {
  yes: 'approve as proposed',
  no: 'reject / do not do this',
  rethink: 'not like this; send it back with the note as the reason',
  upgrade: 'yes, and go further than proposed; the note says how',
};

const NOTE_MAX = 2000;

export function Page() {
  const { id = '' } = useParams<{ id: string }>();
  const projectId = id.trim();
  const [searchParams, setSearchParams] = useSearchParams();

  const decisions = useProjectDecisions(projectId || null);
  const project = useTeamProject(projectId || null);
  const projectName = projectRow(project.data?.data)?.name ?? projectId;

  const env = decisions.data;
  const data = env?.data ?? null;
  const notFound = env?.status === 404;
  const registerOk = data?.ok === true;
  const items = registerOk ? data?.items ?? [] : [];
  const groups = registerOk ? data?.groups ?? [] : [];
  const counts = registerOk ? data?.counts ?? null : null;

  const group = searchParams.get('group') ?? '';
  const unansweredOnly = searchParams.get('unanswered') === '1';
  const blockingOnly = searchParams.get('blocking') === '1';
  const domain = searchParams.get('domain') ?? '';
  const kind = searchParams.get('kind') ?? '';
  const filters: DecisionFilters = { group, unansweredOnly, blockingOnly, domain, kind };

  const setParam = (key: string, value: string) => {
    const next = new URLSearchParams(searchParams);
    if (value) next.set(key, value);
    else next.delete(key);
    setSearchParams(next, { replace: true });
  };

  const groupCounts = countByGroup(items);
  const domains = domainOptions(items);
  const kinds = kindOptions(items);
  const filtered = filterDecisionItems(items, filters);

  const asOf = registerOk ? data?.as_of ?? null : null;
  const note = registerOk ? data?.note ?? null : null;
  const description = [
    asOf ? `As of ${asOf}.` : null,
    note ?? 'Pending owner decisions and flags for this project. Answers are recorded for the team; nothing here executes, flips a flag or clears a gate.',
  ].filter(Boolean).join(' ');

  return (
    <>
      <nav aria-label="Breadcrumb" className="flex flex-wrap items-center gap-1 text-sm text-text-2">
        <Link to="/projects" className="font-medium text-primary hover:underline">Projects</Link>
        <ChevronRight size={14} className="text-text-3" />
        <Link to={`/projects/${projectId}`} className="font-medium text-primary hover:underline">{projectName}</Link>
        <ChevronRight size={14} className="text-text-3" />
        <span className="text-text">Decisions</span>
      </nav>

      <OpsHeader domain={projectName || 'Project'} title="Decisions" description={description}>
        <Stat label="Total" value={fmtInt(counts?.total)} />
        <Stat label="Blocking" value={fmtInt(counts?.blocking)} />
        <Stat label="Answered" value={fmtInt(counts?.answered)} />
        <Stat label="Unanswered" value={fmtInt(counts?.unanswered)} />
      </OpsHeader>

      {registerOk && groups.length > 0 ? (
        <nav aria-label="Decision groups" className="team-subnav">
          <button type="button" aria-current={group === '' ? 'page' : undefined} onClick={() => setParam('group', '')} className="team-tab">
            All &middot; {items.length}
          </button>
          {groups.map((g) => (
            <button
              key={g.id}
              type="button"
              aria-current={group === g.id ? 'page' : undefined}
              onClick={() => setParam('group', g.id)}
              className="team-tab"
            >
              {g.name ?? g.id} &middot; {groupCounts[g.id] ?? 0}
            </button>
          ))}
        </nav>
      ) : null}

      <PanelCard
        eyebrow={asOf ? `Register · as of ${asOf}` : 'Register'}
        title="Pending decisions"
        description="One card per item. Answering records a choice, an option and a note to the answer log — it never executes anything, flips a flag or clears a gate."
        action={
          <div className="flex flex-wrap items-center gap-2">
            <label className="flex h-9 items-center gap-2 rounded-control border border-line bg-surface-2 px-3 text-sm font-medium text-text">
              <input type="checkbox" checked={unansweredOnly} onChange={(e) => setParam('unanswered', e.target.checked ? '1' : '')} />
              Unanswered only
            </label>
            <label className="flex h-9 items-center gap-2 rounded-control border border-line bg-surface-2 px-3 text-sm font-medium text-text">
              <input type="checkbox" checked={blockingOnly} onChange={(e) => setParam('blocking', e.target.checked ? '1' : '')} />
              Blocking only
            </label>
            <select
              value={domain}
              onChange={(e) => setParam('domain', e.target.value)}
              aria-label="Domain"
              className="h-9 rounded-control border border-line bg-surface-2 px-3 text-sm text-text outline-none focus:border-primary"
            >
              <option value="">all domains</option>
              {domains.map((d) => <option key={d} value={d}>{d}</option>)}
            </select>
            <select
              value={kind}
              onChange={(e) => setParam('kind', e.target.value)}
              aria-label="Kind"
              className="h-9 rounded-control border border-line bg-surface-2 px-3 text-sm text-text outline-none focus:border-primary"
            >
              <option value="">all kinds</option>
              {kinds.map((k) => <option key={k} value={k}>{k}</option>)}
            </select>
          </div>
        }
      >
        {decisions.isLoading ? (
          <Skeleton />
        ) : notFound ? (
          <EmptyNote>No decision register for this project</EmptyNote>
        ) : !registerOk ? (
          <DegradedNote status={{ degraded: true, error: data?.error ?? env?.error ?? 'register unreadable' }} what="Decision register" />
        ) : (
          <>
            <DegradedNote status={{ degraded: env?.degraded ?? false, error: env?.error ?? null }} what="Decision register" />
            {filtered.length === 0 ? (
              <EmptyNote>{items.length === 0 ? 'No items in the register.' : 'No items match these filters.'}</EmptyNote>
            ) : (
              <ul className="space-y-3">
                {filtered.map((item) => (
                  <DecisionCard key={item.id} projectId={projectId} item={item} />
                ))}
              </ul>
            )}
          </>
        )}
      </PanelCard>

      <p className="text-xs text-text-3">
        Answers are recorded for the team — nothing on this page executes, flips a flag or clears a gate.
      </p>
    </>
  );
}

function DecisionCard({ projectId, item }: { projectId: string; item: DecisionItem }) {
  const qc = useQueryClient();
  const { toast } = useToast();
  const answered = item.answer != null;

  const [editing, setEditing] = useState(!answered);
  const [choice, setChoice] = useState<DecisionChoice | null>(item.answer?.choice ?? null);
  const [option, setOption] = useState<string | null>(item.answer?.option ?? null);
  const [note, setNote] = useState(item.answer?.note ?? '');
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const beginEdit = () => {
    setChoice(item.answer?.choice ?? null);
    setOption(item.answer?.option ?? null);
    setNote(item.answer?.note ?? '');
    setError(null);
    setEditing(true);
  };

  const canSave = choice != null || option != null || note.trim().length > 0;

  const save = async () => {
    if (!canSave || saving) return;
    setSaving(true);
    setError(null);
    const result = await answerDecision(projectId, item.id, { choice, option, note: note.trim() });
    setSaving(false);
    const body = result.data;
    if (result.degraded || body?.ok === false) {
      setError(body?.error ?? result.error ?? 'The control plane refused this answer.');
      return;
    }
    toast(`Recorded ${choice ?? (option ? `"${option}"` : 'a note')} for ${item.title}`);
    setEditing(false);
    await qc.invalidateQueries({ queryKey: ['team', 'decisions', projectId] });
  };

  const answerSummary = (a: DecisionAnswer) => [a.choice, a.option].filter((v): v is string => !!v).join(' — ') || 'noted';

  return (
    <li className="rounded-[12px] border border-line-2 bg-surface p-4 shadow-sm">
      <div className="flex flex-wrap items-center gap-2">
        <Badge label={item.kind} tone="violet" />
        {item.blocking === true ? (
          <Badge label="Blocking" tone="red" />
        ) : item.blocking === null ? (
          <Badge label="Blocking: unknown" tone="slate" />
        ) : null}
        <Badge label={item.domain} tone="blue" />
        {item.gate ? <Badge label={`gate ${item.gate}`} tone="slate" /> : null}
        {item.gate_status ? <Badge label={statusLabel(item.gate_status)} tone={statusTone(item.gate_status)} /> : null}
      </div>

      <h3 className="mt-3 text-sm font-medium text-text">{item.title}</h3>
      <p className="mt-2 text-base font-medium leading-6 text-text">{item.question}</p>
      {item.context ? <p className="mt-2 text-sm text-text-2">{item.context}</p> : null}
      {item.recommendation ? (
        <p className="mt-2 text-sm text-text-2"><span className="font-medium text-text">Recommended: </span>{item.recommendation}</p>
      ) : null}

      <div className="mt-3 flex flex-wrap items-center gap-2">
        <span className="w-full break-all font-mono text-[11px] text-text-3 sm:w-auto sm:min-w-0 sm:flex-1">{item.source_repo} &middot; {item.source}</span>
        <CopyButton value={`${item.source_repo} · ${item.source}`} label="Copy" title="Copy the source reference" />
        {item.doc_date ? <span className="text-xs text-text-3">{item.doc_date}</span> : null}
      </div>

      {answered && !editing ? (
        <div className="mt-4 rounded-control border border-line bg-surface-2 px-3 py-2 text-sm">
          <div className="flex flex-wrap items-center justify-between gap-2">
            <span className="text-text-2">
              Answered <span className="font-medium text-text">{answerSummary(item.answer!)}</span>
              {' '}&middot; {fmtRelative(item.answer!.ts)} ({fmtInt(item.answers_count)} answer{item.answers_count === 1 ? '' : 's'})
            </span>
            <button type="button" onClick={beginEdit} className="text-xs font-medium text-primary hover:underline">Change answer</button>
          </div>
          {item.answer!.note ? <p className="mt-1 text-text-2">{item.answer!.note}</p> : null}
        </div>
      ) : (
        <div className="mt-4 space-y-3 border-t border-line-2 pt-3">
          {error ? <ErrorBox title="Not recorded" description={error} /> : null}

          <fieldset>
            <legend className="mb-1 text-xs font-medium uppercase tracking-[0.08em] text-text-3">Answer</legend>
            <div className="flex flex-wrap gap-2">
              {CHOICES.map((c) => (
                <label
                  key={c}
                  className={`flex items-center gap-2 rounded-control border px-3 py-1.5 text-sm capitalize ${choice === c ? 'border-primary bg-surface-2 text-text' : 'border-line bg-surface-2 text-text-2'}`}
                >
                  <input
                    type="radio"
                    name={`decision-choice-${item.id}`}
                    value={c}
                    checked={choice === c}
                    onChange={() => setChoice(c)}
                  />
                  {c}
                </label>
              ))}
            </div>
            {choice ? <p className="mt-1.5 text-xs text-text-3">{CHOICE_HELP[choice]}</p> : null}
          </fieldset>

          {item.options && item.options.length > 0 ? (
            <fieldset>
              <legend className="mb-1 text-xs font-medium uppercase tracking-[0.08em] text-text-3">Which option?</legend>
              <div className="flex flex-wrap gap-2">
                {item.options.map((opt) => (
                  <label
                    key={opt}
                    className={`flex items-center gap-2 rounded-control border px-3 py-1.5 text-sm ${option === opt ? 'border-primary bg-surface-2 text-text' : 'border-line bg-surface-2 text-text-2'}`}
                  >
                    <input
                      type="radio"
                      name={`decision-option-${item.id}`}
                      value={opt}
                      checked={option === opt}
                      onChange={() => setOption(opt)}
                    />
                    {opt}
                  </label>
                ))}
              </div>
            </fieldset>
          ) : null}

          <div>
            <label htmlFor={`decision-note-${item.id}`} className="mb-1 flex items-center justify-between text-xs font-medium uppercase tracking-[0.08em] text-text-3">
              <span>Note</span>
              <span>{note.length}/{NOTE_MAX}</span>
            </label>
            <textarea
              id={`decision-note-${item.id}`}
              value={note}
              onChange={(e) => setNote(e.target.value.slice(0, NOTE_MAX))}
              maxLength={NOTE_MAX}
              rows={3}
              placeholder={item.answer_shape === 'free_text' ? 'Your answer' : 'Why / how (optional)'}
              className="w-full resize-y rounded-control border border-line bg-surface-2 px-3 py-2 text-sm text-text outline-none focus:border-primary"
            />
            {(choice === 'rethink' || choice === 'upgrade') && note.trim().length === 0 ? (
              <p className="mt-1 text-xs text-[#E79800]">Add a note so the team knows how.</p>
            ) : null}
          </div>

          <div className="flex items-center justify-end gap-2">
            {answered ? (
              <button type="button" onClick={() => { setEditing(false); setError(null); }} className="h-9 rounded-control border border-line bg-surface-2 px-3 text-sm font-medium text-text">
                Cancel
              </button>
            ) : null}
            <button type="button" onClick={() => void save()} disabled={!canSave || saving} className="btn-primary h-9 rounded-control px-4 text-sm font-medium disabled:opacity-50">
              {saving ? 'Saving…' : 'Save'}
            </button>
          </div>
        </div>
      )}
    </li>
  );
}
