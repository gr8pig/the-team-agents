import React, { useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Plus, RefreshCw } from 'lucide-react';
import { OpsHeader, PanelCard, Stat } from '../../ui';
import { useTeamTasks, useTeamWork } from '../../team-api';
import { PROJECTS } from '../../registry.generated';
import { DegradedNote, fmtInt } from '../team/common';
import { NewTaskSheet } from '../team/new-task';
import { WorkBoard } from './board';
import { laneFor } from './board-model';
import { BudgetPanel } from './budget';

export function Page() {
  const [params, setParams] = useSearchParams();
  const project = params.get('project') ?? '';
  const blockingOnly = params.get('blocking') === '1';
  const [query, setQuery] = useState('');
  const [formOpen, setFormOpen] = useState(false);
  const work = useTeamWork(null);
  const tasks = useTeamTasks(null);
  const items = work.data?.data?.items ?? [];
  const projects = [...new Set([...PROJECTS.map((p) => p.id), ...items.map((r) => r.project ?? '')])].filter(Boolean);
  const taskRows = (tasks.data?.data?.tasks ?? []).filter((t) => !blockingOnly && (!project || (t.project ?? t.board) === project)).filter((t) => `${t.title} ${t.body ?? ''} ${t.assignee}`.toLowerCase().includes(query.toLowerCase()));
  const runs = items.filter((r) => (!project || r.project === project) && (!blockingOnly || (r.review_blocking_count ?? 0) > 0)).filter((r) => `${r.title ?? ''} ${r.summary ?? ''} ${r.task_id}`.toLowerCase().includes(query.toLowerCase()));
  const needsYou = runs.filter((r) => laneFor(r.status ?? r.state, r) === 'attention').length;
  return <>
    <OpsHeader domain="Team" title="Work across the team." description="Follow the plan and the results in one place. See what needs your input, read an agent's output, and turn the next step into a clear brief.">
      <Stat label="Planned tasks" value={tasks.isLoading ? '…' : fmtInt(taskRows.length)} />
      <Stat label="Agent runs" value={work.isLoading ? '…' : fmtInt(runs.length)} />
      <Stat label="Results needing you" value={needsYou} />
      <Stat label="Completed runs" value={runs.filter((r) => laneFor(r.status ?? r.state, r) === 'done').length} />
    </OpsHeader>
    <BudgetPanel key={project} project={project || null} />
    <PanelCard eyebrow="Work board" title={project ? PROJECTS.find((p) => p.id === project)?.name ?? project : 'All projects'} description="Read the result from a run card. Open a planned task to see its instructions and acceptance criteria."
      action={<div className="flex flex-wrap items-center gap-2">
        <select aria-label="Project" value={project} onChange={(e) => { const next = new URLSearchParams(params); if (e.target.value) next.set('project', e.target.value); else next.delete('project'); setParams(next); }} className="action-button"><option value="">All projects</option>{projects.map((p) => <option key={p} value={p}>{PROJECTS.find((row) => row.id === p)?.name ?? p}</option>)}</select>
        <input type="search" aria-label="Search work" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search work…" className="min-w-0 basis-full rounded-control sm:basis-auto sm:flex-1 border border-line-2 bg-surface px-3 py-2 text-sm" />
        <button type="button" className="action-button" onClick={() => { void work.refetch(); void tasks.refetch(); }}><RefreshCw size={14} /> Refresh</button>
        <button type="button" className="btn-primary inline-flex items-center gap-2 rounded-control px-4 py-2 text-sm font-medium" onClick={() => setFormOpen(true)}><Plus size={14} /> New task</button>
      </div>}>
      {blockingOnly ? <p className="mb-4 text-sm text-danger">Showing runs with blocking review findings. <button className="font-medium text-primary" type="button" onClick={() => { const next = new URLSearchParams(params); next.delete('blocking'); setParams(next); }}>Show all work</button></p> : null}
      {[['Agent runs', work.data], ['Planned tasks', tasks.data]].map(([label, env]) => { const result = env as typeof work.data; return result?.degraded || (result?.data as { ok?: boolean } | null)?.ok === false ? <DegradedNote key={String(label)} status={{ degraded: true, error: result?.error ?? 'This source could not be loaded.' }} what={String(label)} /> : null; })}
      {work.isLoading || tasks.isLoading ? <p className="mb-4 text-sm text-text-2">Loading work…</p> : null}
      {query && taskRows.length + runs.length === 0 ? <p className="mb-4 text-sm text-text-2">No work matches this search. <button type="button" className="font-medium text-primary" onClick={() => setQuery('')}>Clear search</button></p> : null}
      <WorkBoard key={blockingOnly ? 'blocking' : 'all'} tasks={taskRows} runs={runs} project={project || undefined} board={project || undefined} initialLane={blockingOnly ? 'attention' : 'proposed'} />
      {(work.data?.data?.total ?? 0) > items.length ? <p className="mt-4 text-xs text-text-2">Showing the {items.length} most recent runs of {work.data?.data?.total}. The Runs page contains the full history.</p> : null}
    </PanelCard>
    <NewTaskSheet open={formOpen} onClose={() => setFormOpen(false)} boardOptions={tasks.data?.data?.boards ?? []} defaultBoard={project || null} />
  </>;
}
