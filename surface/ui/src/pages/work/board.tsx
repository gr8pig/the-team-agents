import React, { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { ArrowUpRight, Plus } from 'lucide-react';
import { Badge } from '../../ui';
import type { TeamRun, TeamTask } from '../../team-api';
import { CopyButton, fmtRelative, statusLabel, statusTone } from '../team/common';
import { NewTaskSheet, type TaskDraft } from '../team/new-task';
import { LANES, laneFor, taskLane, taskStage, taskBody } from './board-model';
import { TaskProgress } from '../team/task-progress';
import { attributionLabel } from '../projects/attribution';

export interface WorkProposal { id: string; title: string; objective: string; source: string; assignee?: string }
export interface WorkOutput { id: string; title: string; summary?: string; source: string }

export function WorkBoard({ tasks, runs = [], proposals = [], outputs = [], project, board, assignee, domain, initialLane = 'proposed', focusTaskId }: {
  tasks: TeamTask[]; runs?: TeamRun[]; proposals?: WorkProposal[]; outputs?: WorkOutput[]; project?: string; board?: string; assignee?: string; domain?: string; initialLane?: (typeof LANES)[number]['id']; focusTaskId?: string | null;
}) {
  const [draft, setDraft] = useState<(TaskDraft & { board: string }) | undefined>();
  const [activeLane, setActiveLane] = useState<(typeof LANES)[number]['id']>(initialLane);
  const boardElement = useRef<HTMLDivElement>(null);
  const focused = tasks.find((task) => task.id === focusTaskId);
  const focusLane = focused ? taskLane(focused) : null;
  useEffect(() => {
    if (focusLane && LANES.some((lane) => lane.id === focusLane)) setActiveLane(focusLane as (typeof LANES)[number]['id']);
  }, [focusTaskId, focusLane]);
  const followup = (title: string, objective: string, source: string, itemProject?: string | null, itemBoard?: string | null, owner?: string | null, domainId?: string) => {
    const pid = itemProject ?? project ?? '';
    setDraft({ title: `Follow up: ${title}`, objective: `Follow up on this work.\n\n${objective}\n\nSource: ${source}`, project: pid, board: itemBoard ?? board ?? pid, assignee: owner ?? assignee ?? pid, domain: domainId ?? domain });
  };
  const taskCard = (task: TeamTask) => {
    const brief = taskBody(task.body);
    return (
      <article key={`task:${task.board}/${task.id}`} className="work-card">
        <div className="flex flex-wrap items-center gap-1.5"><span className="work-source">{task.is_draft ? 'Task draft' : 'Agent task'}</span><Badge label={taskStage(task)} tone={task.is_draft ? 'slate' : statusTone(task.status)} /></div>
        <h3 className="mt-2 text-sm font-medium leading-6 text-text">{task.title || 'Untitled task'}</h3>
        {brief.objective ? <p className="mt-2 line-clamp-3 whitespace-pre-line text-sm leading-6 text-text-2">{brief.objective}</p> : null}
        <p className="mt-3 text-xs text-text-2">{task.assignee ?? 'Unassigned'}{task.priority ? ` · ${task.priority} priority` : ''}</p>
        <TaskProgress task={task} compact />
        {task.latest_run?.summary ? <p className="mt-2 line-clamp-3 text-sm leading-6 text-text-2">{task.latest_run.summary}</p> : null}
        {task.latest_run?.attempt_count ? <p className="mt-2 text-xs text-text-3">{task.latest_run.attempt_count} {task.latest_run.attempt_count === 1 ? 'attempt' : 'attempts'} recorded</p> : null}
        {attributionLabel(task.domain) ? <span title={task.domain?.evidence ?? undefined} className="mt-2 inline-block"><Badge label={attributionLabel(task.domain)!} tone="violet" /></span> : null}
        {task.project && !project ? <p className="mt-1 text-xs text-text-2">{task.project}</p> : null}
        <details className="mt-3 text-sm">
          <summary className="cursor-pointer font-medium text-primary">Read brief</summary>
          <div className="mt-2 space-y-2 whitespace-pre-wrap break-words text-text-2">
            <p>{brief.objective || 'No instructions recorded.'}</p>
            {brief.acceptance.length > 0 ? <><p className="font-medium text-text">What done looks like</p><ul className="list-inside list-disc">{brief.acceptance.map((a, i) => <li key={i}>{a}</li>)}</ul></> : null}
            <p className="font-mono text-xs">{task.id}{task.branch ? ` · ${task.branch}` : ''}</p>
            <CopyButton value={task.body ?? task.title ?? task.id} label="Copy brief" />
          </div>
        </details>
        <div className="mt-3 flex flex-wrap gap-2">
          {task.board ?? board ? <Link className="action-button" to={`/tasks?${new URLSearchParams({ board: task.board ?? board!, task: task.id })}`}>Open task <ArrowUpRight size={14} /></Link> : null}
          <button type="button" className="action-button" onClick={() => followup(task.title ?? task.id, brief.objective, `Board ${task.board ?? board}, task ${task.id}`, task.project, task.board, task.assignee, task.domain?.id)}><Plus size={13} /> Plan follow-up</button>
        </div>
        <p className="mt-3 text-xs text-text-3">Updated {fmtRelative(task.updated_at)}</p>
      </article>
    );
  };
  const runCard = (run: TeamRun) => (
    <article key={`run:${run.project}/${run.task_id}`} className="work-card">
      <div className="flex flex-wrap items-center gap-1.5"><span className="work-source">Agent run</span><Badge label={statusLabel(run.status ?? run.state)} tone={statusTone(run.status ?? run.state)} /></div>
      <h3 className="mt-2 text-sm font-medium leading-6 text-text">{run.title ?? run.task_id}</h3>
      {run.summary ? <p className="mt-2 line-clamp-3 text-sm leading-6 text-text-2">{run.summary}</p> : <p className="mt-2 text-sm text-text-2">No result summary recorded yet.</p>}
      <div className="mt-3 flex flex-wrap gap-1.5">
        {(run.review_blocking_count ?? 0) > 0 ? <Badge label={`${run.review_blocking_count} blocking`} tone="red" /> : null}
        {run.needs_human ? <Badge label="Needs your input" tone="amber" /> : null}
        {run.review_stale ? <Badge label="Review is out of date" tone="amber" /> : null}
        {['medium', 'high'].includes(run.risk ?? '') && !run.has_review ? <Badge label="Review required" tone="amber" /> : null}
        {(run.tests_failed ?? 0) > 0 ? <Badge label={`${run.tests_failed} failed tests`} tone="red" /> : null}
        {run.review_verdict ? <Badge label={statusLabel(run.review_verdict)} tone={run.review_verdict === 'approve' ? 'emerald' : 'amber'} /> : null}
      </div>
      <p className="mt-3 text-xs text-text-2">{run.project}{run.engine ? ` · ${run.engine}` : ''}</p>
      {run.cost?.amount_usd != null ? <p className="mt-1 text-xs text-text-2">{run.cost.status === 'estimated' ? 'Estimated' : 'Reported'} cost ${run.cost.amount_usd.toFixed(4)}</p> : null}
      {run.budget?.status === 'blocked' ? <p className="mt-2 text-xs text-warning">{run.budget.reason ?? 'Waiting for budget'}</p> : null}
      {attributionLabel(run.domain) ? <span title={run.domain?.evidence ?? undefined} className="mt-2 inline-block"><Badge label={attributionLabel(run.domain)!} tone="violet" /></span> : null}
      <Link className="action-button mt-3" to={`/projects/${encodeURIComponent(run.project ?? project ?? '')}/work/${encodeURIComponent(run.task_id)}`}>Read result <ArrowUpRight size={14} /></Link>
      {run.pr_url && /^https?:\/\//i.test(run.pr_url) ? <a className="action-button mt-2" href={run.pr_url} target="_blank" rel="noreferrer">Open pull request <ArrowUpRight size={14} /></a> : null}
      <p className="mt-3 text-xs text-text-3">{fmtRelative(run.finished_at ?? run.started_at)}</p>
    </article>
  );
  const otherTasks = tasks.filter((t) => taskLane(t) === 'other');
  const otherRuns = runs.filter((r) => laneFor(r.status ?? r.state, r) === 'other');
  const archivedTasks = tasks.filter((t) => taskLane(t) === 'archived');
  const archivedRuns = runs.filter((r) => laneFor(r.status ?? r.state, r) === 'archived');
  return (
    <>
      <nav aria-label="Work stages" className="mb-3 flex flex-wrap gap-1.5 min-[1400px]:hidden">
        {LANES.map((lane) => <button key={lane.id} type="button" className="action-button" aria-pressed={activeLane === lane.id} onClick={() => { setActiveLane(lane.id); requestAnimationFrame(() => boardElement.current?.querySelector(`[data-lane="${lane.id}"]`)?.scrollIntoView({ behavior: 'smooth', block: 'nearest', inline: 'start' })); }}>{lane.label}</button>)}
      </nav>
      <div ref={boardElement} className="team-board" role="region" aria-label="Agent work board" tabIndex={0}>
        {LANES.map((lane) => {
          const ts = tasks.filter((t) => taskLane(t) === lane.id);
          const rs = runs.filter((r) => laneFor(r.status ?? r.state, r) === lane.id);
          const ps = lane.id === 'proposed' ? proposals : [];
          const os = lane.id === 'done' ? outputs : [];
          const count = ts.length + rs.length + ps.length + os.length;
          return (
            <section className="team-board-col" key={lane.id} data-lane={lane.id} data-active={activeLane === lane.id} aria-label={lane.label}>
              <header className="mb-3 border-t-2 border-line-2 px-1 pt-3">
                <div className="flex items-center justify-between gap-2"><h2 className="font-medium text-text">{lane.label}</h2><Badge label={String(count)} tone={lane.tone} /></div>
                <p className="mt-1 text-xs text-text-2">{lane.note}</p>
              </header>
              <div className="space-y-3">
                {ps.map((p) => <article key={`proposal:${p.id}`} className="work-card"><span className="work-source">Agent suggestion</span><h3 className="mt-2 text-sm font-medium leading-6 text-text">{p.title}</h3><p className="mt-2 line-clamp-3 text-sm leading-6 text-text-2">{p.objective}</p><button type="button" className="action-button mt-3" onClick={() => setDraft({ title: p.title, objective: `${p.objective}\n\nProposed by ${p.assignee ?? assignee ?? 'the agent'}.\nSource: ${p.source}`, project: project ?? '', board: board ?? project ?? '', assignee: p.assignee ?? assignee })}><Plus size={14} /> Add to plan</button></article>)}
                {ts.map(taskCard)}
                {rs.map(runCard)}
                {os.map((o) => <article key={`output:${o.id}`} className="work-card"><span className="work-source">Output produced</span><h3 className="mt-2 text-sm font-medium leading-6 text-text">{o.title}</h3>{o.summary ? <p className="mt-2 line-clamp-3 text-sm leading-6 text-text-2">{o.summary}</p> : null}<a className="action-button mt-3" href={`#output-${encodeURIComponent(o.id)}`}>Read output <ArrowUpRight size={14} /></a></article>)}
                {count === 0 ? <p className="py-5 text-sm text-text-2">{lane.id === 'proposed' ? 'No proposed work yet.' : lane.id === 'next' ? 'Nothing scheduled yet.' : lane.id === 'working' ? 'No work in progress.' : lane.id === 'attention' ? 'Nothing needs your input.' : 'No completed work yet.'}</p> : null}
              </div>
            </section>
          );
        })}
      </div>
      {otherTasks.length + otherRuns.length > 0 ? <section className="mt-5"><h2 className="mb-3 font-medium text-text">Other reported states</h2><div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">{otherTasks.map(taskCard)}{otherRuns.map(runCard)}</div></section> : null}
      {archivedTasks.length + archivedRuns.length > 0 ? <details className="mt-5"><summary className="cursor-pointer text-sm font-medium text-text-2">Archived and cancelled ({archivedTasks.length + archivedRuns.length})</summary><div className="mt-3 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">{archivedTasks.map(taskCard)}{archivedRuns.map(runCard)}</div></details> : null}
      {runs.length > 0 && tasks.length > 0 ? <p className="mt-4 text-xs text-text-2">Planned tasks and agent runs are separate records. A run is linked to a task only when the source records establish that connection.</p> : null}
      <NewTaskSheet open={draft != null} onClose={() => setDraft(undefined)} boardOptions={draft ? [draft.board] : []} defaultBoard={draft?.board} initial={draft} />
    </>
  );
}
