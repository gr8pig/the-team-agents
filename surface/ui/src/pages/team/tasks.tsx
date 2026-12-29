import React, { useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { Plus, RefreshCw } from 'lucide-react';
import { OpsHeader, PanelCard, Stat } from '../../ui';
import { useTeamTasks } from '../../team-api';
import { PROFILES } from '../../registry.generated';
import { DegradedNote, fmtInt, fmtRelative } from './common';
import { NewTaskSheet } from './new-task';
import { WorkBoard } from '../work/board';
import { taskLane } from '../work/board-model';
import { TaskDetailSheet } from './task-detail';

export function Page() {
  const [params, setParams] = useSearchParams();
  const board = params.get('board') ?? '';
  const assignee = params.get('assignee') ?? '';
  const initial = useMemo(() => assignee ? { assignee } : undefined, [assignee]);
  const [query, setQuery] = useState('');
  const [formOpen, setFormOpen] = useState(false);
  const tasks = useTeamTasks(null);
  const data = tasks.data?.data;
  const boards = data?.boards ?? [];
  const rows = (data?.tasks ?? []).filter((t) => (!board || t.board === board) && (!assignee || (assignee === 'Unassigned' ? !t.assignee : t.assignee === assignee)));
  const shown = rows.filter((t) => `${t.title ?? ''} ${t.body ?? ''} ${t.assignee ?? ''}`.toLowerCase().includes(query.toLowerCase()));
  const boardRows = (data?.tasks ?? []).filter((t) => (!board || t.board === board) && taskLane(t) !== 'archived');
  const workloads = [...new Set(boardRows.map((t) => t.assignee ?? 'Unassigned'))].sort().map((name) => {
    const assigned = boardRows.filter((t) => (t.assignee ?? 'Unassigned') === name);
    return { name, working: assigned.filter((t) => taskLane(t) === 'working').length, next: assigned.filter((t) => taskLane(t) === 'next').length, attention: assigned.filter((t) => taskLane(t) === 'attention').length, drafts: assigned.filter((t) => taskLane(t) === 'proposed').length };
  }).filter((agent) => agent.working + agent.next + agent.attention + agent.drafts > 0);
  const assignees = [...new Set([assignee, ...rows.map((t) => t.assignee ?? ''), ...PROFILES.map((p) => p.name)])].filter(Boolean).sort();
  const setFilter = (key: string, value: string) => { const next = new URLSearchParams(params); if (value) next.set(key, value); else next.delete(key); setParams(next); };
  const available = tasks.data && !tasks.data.degraded && (data as { ok?: boolean } | null)?.ok !== false;
  return <>
    <OpsHeader domain="Team" title="Manage the team's work." description="Create a draft, assign an agent, then start the task when it is ready. Follow each card through the agent's recorded progress and results.">
      <Stat label="Tasks" value={tasks.isLoading ? '…' : fmtInt(rows.length)} />
      <Stat label="Up next" value={rows.filter((t) => taskLane(t) === 'next').length} />
      <Stat label="In progress" value={rows.filter((t) => taskLane(t) === 'working').length} />
      <Stat label="Needs you" value={rows.filter((t) => taskLane(t) === 'attention').length} />
    </OpsHeader>
    <PanelCard eyebrow="Work board" title={board ? `${board}${assignee ? ` · ${assignee}` : ''}` : 'All projects'} description="Cards show draft, queued, working and completed stages from recorded activity. Open a task to edit, assign, start or hold it."
      action={<div className="flex flex-wrap gap-2">
        <select aria-label="Project board" value={board} onChange={(e) => setFilter('board', e.target.value)} className="action-button"><option value="">All boards</option>{[...new Set([...boards, ...(board ? [board] : [])])].map((b) => <option key={b} value={b}>{b}</option>)}</select>
        <select aria-label="Agent" value={assignee} onChange={(e) => setFilter('assignee', e.target.value)} className="action-button"><option value="">All agents</option>{assignees.map((a) => <option key={a} value={a}>{a}</option>)}</select>
        <input type="search" aria-label="Search tasks" value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Search tasks…" className="min-w-0 basis-full rounded-control sm:basis-auto sm:flex-1 border border-line-2 bg-surface px-3 py-2 text-sm" />
        <button type="button" className="action-button" onClick={() => void tasks.refetch()}><RefreshCw size={14} /> Refresh</button>
        <button type="button" className="btn-primary inline-flex items-center gap-2 rounded-control px-4 py-2 text-sm font-medium" onClick={() => setFormOpen(true)}><Plus size={14} /> New task</button>
      </div>}>
      {!available && !tasks.isLoading ? <DegradedNote status={{ degraded: true, error: tasks.data?.error ?? 'Some task boards could not be loaded.' }} what="Task boards" /> : null}
      {available ? <>
        <p className="mb-3 text-xs text-text-3" role="status">Progress refreshes every 15 seconds · Last checked {fmtRelative(tasks.data?.fetchedAt ? new Date(tasks.data.fetchedAt).toISOString() : null)}</p>
        {workloads.length > 0 ? <section aria-label="Agent workload" className="mb-5 grid gap-2 sm:grid-cols-2 lg:grid-cols-4">{workloads.map((agent) => <button key={agent.name} type="button" aria-pressed={assignee === agent.name} onClick={() => setFilter('assignee', assignee === agent.name ? '' : agent.name)} className={`rounded-control border p-3 text-left ${assignee === agent.name ? 'border-primary bg-surface-2' : 'border-line-2 bg-surface'}`}><span className="text-sm font-medium text-text">{agent.name}</span><span className="mt-1 block text-xs leading-5 text-text-2">{agent.working} working · {agent.next} up next{agent.attention ? ` · ${agent.attention} needs you` : ''}{agent.drafts ? ` · ${agent.drafts} drafts` : ''}</span></button>)}</section> : null}
      </> : null}
      {tasks.isLoading ? <p className="text-sm text-text-2">Loading the work plan…</p> : <>
        {query && shown.length === 0 ? <p className="mb-4 text-sm text-text-2">No tasks match this search. <button type="button" className="font-medium text-primary" onClick={() => setQuery('')}>Clear search</button></p> : null}
        <WorkBoard tasks={shown} project={board || undefined} board={board || undefined} assignee={assignee || undefined} focusTaskId={params.get('task')} />
      </>}
    </PanelCard>
    <NewTaskSheet open={formOpen} onClose={() => setFormOpen(false)} boardOptions={boards} defaultBoard={board || null} initial={initial} onCreated={(createdBoard, id) => { const next = new URLSearchParams(params); next.set('board', createdBoard); next.set('task', id); setParams(next); }} />
    <TaskDetailSheet key={`${board}/${params.get('task')}`} board={board || null} id={params.get('task')} onClose={() => { const next = new URLSearchParams(params); next.delete('task'); setParams(next); }} />
  </>;
}
