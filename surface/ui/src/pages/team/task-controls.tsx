import React, { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { ErrorBox } from '../../ui';
import { taskAction, type TeamTask, type TaskAction } from '../../team-api';
import { PROFILES } from '../../registry.generated';
import { taskBody } from '../work/board-model';

const fieldClass = 'w-full rounded-control border border-line-2 bg-surface px-3 py-2 text-sm';

export function TaskControls({ task, startEnabled, onBusy }: { task: TeamTask; startEnabled: boolean; onBusy: (busy: boolean) => void }) {
  const qc = useQueryClient();
  const [mode, setMode] = useState<'edit' | 'start' | 'hold' | 'archive' | null>(null);
  const [revision, setRevision] = useState(0);
  const [form, setForm] = useState({ title: '', assignee: '', priority: 'medium', objective: '', acceptance: '' });
  const [reason, setReason] = useState('');
  const [posting, setPosting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState('');
  const brief = taskBody(task.body);
  const runnerScheduled = brief.schedule?.mode === 'off_peak' || !!brief.schedule?.not_before || !!brief.schedule?.depends_on?.length;
  const structured = !!task.body?.match(/```json/);
  const active = ['running', 'review'].includes(task.status ?? '');
  const editable = ['blocked', 'scheduled', 'todo'].includes(task.status ?? '');
  const finished = ['done', 'archived', 'cancelled'].includes(task.status ?? '');
  if (!task.controls_supported || task.revision == null || !task.board) return null;
  const begin = (next: NonNullable<typeof mode>) => {
    setRevision(task.revision!); setMode(next); setError(null); setNotice('');
    setForm({ title: task.title ?? '', assignee: task.assignee ?? '', priority: task.priority ?? 'medium', objective: brief.objective, acceptance: brief.acceptance.join('\n') });
    setReason('');
  };
  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (posting || !mode) return;
    const action: TaskAction = mode === 'edit'
      ? { action: 'edit', fields: { title: form.title.trim(), assignee: form.assignee, priority: form.priority, ...(structured ? { objective: form.objective.trim(), acceptance: form.acceptance.split('\n').map((s) => s.trim()).filter(Boolean) } : {}) } }
      : mode === 'start' ? { action: 'start', confirmed: true }
      : mode === 'hold' ? { action: 'hold', reason: reason.trim() }
      : { action: 'archive' };
    setPosting(true); onBusy(true); setError(null);
    const result = await taskAction(task.board!, task.id, revision, action);
    setPosting(false); onBusy(false);
    if (result.degraded || result.data?.ok !== true) { setError(result.error ?? 'The task could not be changed. Your edits are still here.'); return; }
    setMode(null); setNotice(mode === 'start' ? 'Task queued. Progress will update when the agent claims it.' : mode === 'hold' ? 'Task placed on hold.' : mode === 'archive' ? 'Task archived.' : 'Task updated.');
    await Promise.all(['tasks', 'task', 'projects', 'project', 'overview', 'team'].map((key) => qc.invalidateQueries({ queryKey: ['team', key] })));
  };
  return <section aria-label="Manage task" className="rounded-control border border-line-2 bg-surface-2 p-4">
    <h3 className="text-sm font-medium text-text">Manage task</h3>
    {active ? <p className="mt-2 text-sm text-text-2">The agent owns this {task.status === 'review' ? 'review' : 'running task'}. Use feedback to record context or requested changes.</p> : <>
      <div className="mt-3 flex flex-wrap gap-2">
        {!finished ? <button className="action-button" type="button" disabled={!editable || posting} onClick={() => begin('edit')}>Edit and assign</button> : null}
        {editable ? <button className="btn-primary rounded-control px-3 py-2 text-sm disabled:opacity-50" type="button" disabled={!startEnabled || runnerScheduled || posting} onClick={() => begin('start')}>Start task</button> : null}
        {!finished && task.status !== 'scheduled' ? <button className="action-button" type="button" disabled={posting} onClick={() => begin('hold')}>Hold task</button> : null}
        {task.status !== 'archived' ? <button className="action-button" type="button" disabled={posting} onClick={() => begin('archive')}>Archive task</button> : null}
      </div>
      {!finished && !startEnabled ? <p className="mt-2 text-xs text-text-2">Starting agents from the board awaits owner activation. Drafts can be edited and assigned now.</p> : null}
      {!finished && runnerScheduled ? <p className="mt-2 text-xs text-text-2">This saved schedule requires runner dispatch. Python checks its execution window and dependencies before starting.</p> : null}
      {!finished && !editable ? <p className="mt-2 text-xs text-text-2">Hold queued work before changing its brief or assignment.</p> : null}
    </>}
    {notice ? <p className="mt-3 text-sm text-primary" role="status">{notice}</p> : null}
    {mode ? <form onSubmit={(event) => void submit(event)} className="mt-4 space-y-3" aria-label={`${mode} task`}>
      {mode === 'edit' ? <fieldset disabled={posting} className="space-y-3">
        <label className="block text-sm text-text">Task title<input aria-label="Task title" required maxLength={200} className={`${fieldClass} mt-1`} value={form.title} onChange={(e) => setForm({ ...form, title: e.target.value })} /></label>
        <div className="grid gap-3 sm:grid-cols-2">
          <label className="block text-sm text-text">Assigned agent<select aria-label="Assigned agent" required className={`${fieldClass} mt-1`} value={form.assignee} onChange={(e) => setForm({ ...form, assignee: e.target.value })}><option value="">Choose an agent</option>{!PROFILES.some((p) => p.name === form.assignee) && form.assignee ? <option>{form.assignee}</option> : null}{PROFILES.map((p) => <option key={p.name} value={p.name}>{p.name}</option>)}</select></label>
          <label className="block text-sm text-text">Task priority<select aria-label="Task priority" className={`${fieldClass} mt-1`} value={form.priority} onChange={(e) => setForm({ ...form, priority: e.target.value })}>{['low', 'medium', 'high'].map((p) => <option key={p}>{p}</option>)}</select></label>
        </div>
        {structured ? <><label className="block text-sm text-text">Task objective<textarea aria-label="Task objective" required maxLength={4000} rows={4} className={`${fieldClass} mt-1`} value={form.objective} onChange={(e) => setForm({ ...form, objective: e.target.value })} /></label><label className="block text-sm text-text">Acceptance criteria<span className="ml-2 text-xs text-text-3">One per line</span><textarea aria-label="Acceptance criteria" required rows={3} className={`${fieldClass} mt-1`} value={form.acceptance} onChange={(e) => setForm({ ...form, acceptance: e.target.value })} /></label></> : null}
      </fieldset> : mode === 'start' ? <p className="text-sm leading-6 text-text-2">Start “{task.title}” with {task.assignee}? The agent will run this brief in its project workspace and may spend model budget. The task will stay queued until claimed.</p>
        : mode === 'hold' ? <label className="block text-sm text-text">Reason for holding<textarea aria-label="Reason for holding" required maxLength={1000} rows={3} value={reason} onChange={(e) => setReason(e.target.value)} className={`${fieldClass} mt-1`} /></label>
        : <p className="text-sm leading-6 text-text-2">Archive “{task.title}”? Its brief and history will remain available under archived work.</p>}
      {error ? <ErrorBox title="Task not changed" description={error} /> : null}
      <div className="flex gap-2"><button className="btn-primary rounded-control px-4 py-2 text-sm disabled:opacity-50" type="submit" disabled={posting}>{posting ? 'Saving…' : mode === 'edit' ? 'Save changes' : mode === 'start' ? 'Confirm start' : mode === 'hold' ? 'Confirm hold' : 'Confirm archive'}</button><button className="action-button" type="button" disabled={posting} onClick={() => { setMode(null); setError(null); }}>Cancel</button>{error ? <button className="action-button" type="button" onClick={() => void qc.invalidateQueries({ queryKey: ['team', 'task', task.board, task.id] })}>Refresh task</button> : null}</div>
    </form> : null}
  </section>;
}
