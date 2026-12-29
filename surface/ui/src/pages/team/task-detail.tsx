import React, { useEffect, useId, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { Badge, ErrorBox } from '../../ui';
import { commentTask, useTeamTask } from '../../team-api';
import { CopyButton, Sheet, fmtRelative, statusLabel, statusTone } from './common';
import { taskBody, taskStage } from '../work/board-model';
import { TaskControls } from './task-controls';
import { TaskProgress } from './task-progress';

export function TaskDetailSheet({ board, id, onClose }: { board: string | null; id: string | null; onClose: () => void }) {
  const detail = useTeamTask(board, id);
  const feedbackId = useId();
  const qc = useQueryClient();
  const [text, setText] = useState('');
  const [posting, setPosting] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  useEffect(() => { setText(''); setError(null); setSaved(false); }, [board, id]);
  const data = detail.data?.data;
  const task = data?.task;
  const brief = taskBody(task?.body);
  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!board || !id || posting || !text.trim()) return;
    setPosting(true); setError(null); setSaved(false);
    const result = await commentTask(board, id, text.trim());
    setPosting(false);
    if (result.degraded || result.data?.ok !== true) {
      setError(result.error ?? 'Feedback could not be saved. Your message is still here.');
      return;
    }
    setText(''); setSaved(true);
    void qc.invalidateQueries({ queryKey: ['team', 'task', board, id] });
    void qc.invalidateQueries({ queryKey: ['team', 'tasks'] });
    void qc.invalidateQueries({ queryKey: ['team', 'projects'] });
  };
  return <Sheet open={!!board && !!id} title={task?.title ?? 'Task details'} onClose={() => { if (!posting && !busy) onClose(); }}>
    {detail.isLoading ? <p className="text-sm text-text-2">Loading the task…</p> : null}
    {detail.data?.degraded || data?.ok === false ? <ErrorBox title="Task details unavailable" description={detail.data?.error ?? 'The task could not be loaded.'} /> : null}
    {task ? <div className="space-y-6">
      <section className="space-y-3">
        <div className="flex flex-wrap gap-2"><Badge label={taskStage(task)} tone={task.is_draft ? 'slate' : statusTone(task.status)} /><span className="text-sm text-text-2">{task.assignee ?? 'Unassigned'}</span></div>
        <p className="whitespace-pre-wrap break-words text-sm leading-6 text-text-2">{brief.objective || 'No instructions recorded.'}</p>
        {brief.schedule ? <p className="text-sm text-text-2">Execution timing: {brief.schedule.mode === 'off_peak' ? 'Wait for cheaper Flash pricing after approval and runner dispatch.' : 'As soon as approved.'}{brief.schedule.not_before ? ` Earliest start: ${new Date(brief.schedule.not_before).toLocaleString()}.` : ''}</p> : null}
        {brief.acceptance.length ? <div><h3 className="text-sm font-medium text-text">What done looks like</h3><ul className="mt-2 list-inside list-disc space-y-1 text-sm text-text-2">{brief.acceptance.map((item, i) => <li key={i}>{item}</li>)}</ul></div> : null}
        <div className="flex flex-wrap gap-2"><CopyButton value={task.body ?? task.title ?? task.id} label="Copy brief" /><CopyButton value={`${window.location.origin}/tasks?${new URLSearchParams({ board: board!, task: id! })}`} label="Copy task link" /></div>
        <p className="text-xs text-text-3">{board} · {id} · Updated {fmtRelative(task.updated_at ?? task.created_at)}</p>
        <TaskProgress task={task} />
      </section>
      <TaskControls task={task} startEnabled={data?.start_enabled === true} onBusy={setBusy} />
      {data?.result ? <section><h3 className="text-sm font-medium text-text">Recorded result</h3><p className="mt-2 whitespace-pre-wrap break-words text-sm leading-6 text-text-2">{data.result}</p></section> : null}
      {data?.runs?.length ? <section aria-label="Agent attempts"><h3 className="text-sm font-medium text-text">Agent attempts</h3><div className="mt-3 space-y-3">{data.runs.map((run) => <article key={run.id} className="border-b border-line-2 pb-3"><div className="flex flex-wrap items-center gap-2"><Badge label={statusLabel(run.status)} tone={statusTone(run.status)} /><span className="text-xs text-text-2">{run.profile ?? task.assignee} · attempt {run.id}</span></div>{run.summary ? <p className="mt-2 whitespace-pre-wrap break-words text-sm leading-6 text-text-2">{run.summary}</p> : null}{run.error ? <p className="mt-2 whitespace-pre-wrap break-words text-sm text-danger">{run.error}</p> : null}<p className="mt-2 text-xs text-text-3">Started {fmtRelative(run.started_at)}{run.ended_at ? ` · Finished ${fmtRelative(run.ended_at)}` : run.last_heartbeat_at ? ` · Heartbeat ${fmtRelative(run.last_heartbeat_at)}` : ''}</p></article>)}</div><p className="mt-2 text-xs text-text-3">Most recent 10 attempts. These belong to this board card.</p></section> : null}
      {data?.events?.length ? <details><summary className="cursor-pointer text-sm font-medium text-text">Activity history</summary><ol className="mt-3 space-y-3 border-l border-line-2 pl-4">{data.events.map((event) => <li key={event.id}><div className="flex flex-wrap justify-between gap-2 text-xs"><span className="font-medium text-text">{statusLabel(event.kind)}{event.actor ? ` · ${event.actor === 'founder' ? 'You' : event.actor}` : ''}</span><time className="text-text-3">{fmtRelative(event.created_at)}</time></div>{event.text ? <p className="mt-1 whitespace-pre-wrap break-words text-sm text-text-2">{event.text}</p> : null}</li>)}</ol><p className="mt-2 text-xs text-text-3">Most recent 50 recorded events.</p></details> : null}
      <section aria-label="Task discussion">
        <h3 className="text-sm font-medium text-text">Feedback and decisions</h3>
        <p className="mt-1 text-sm leading-6 text-text-2">Leave context, answer a question, or record what should change. Feedback is added to this task’s history.</p>
        {data?.comments_truncated ? <p className="mt-2 text-xs text-text-3">Showing the most recent 100 comments.</p> : null}
        <div className="mt-3 space-y-3">{data?.comments?.length ? data.comments.map((comment) => <article key={comment.id} className="border-b border-line-2 pb-3"><div className="flex flex-wrap justify-between gap-2 text-xs text-text-3"><span>{comment.author === 'founder' ? 'You' : comment.author || 'Unknown author'}</span><time>{fmtRelative(comment.created_at)}</time></div><p className="mt-2 whitespace-pre-wrap break-words text-sm leading-6 text-text-2">{comment.text}</p></article>) : <p className="text-sm text-text-3">No feedback recorded yet.</p>}</div>
        {data?.comments_supported && !detail.data?.degraded ? <form onSubmit={(event) => void submit(event)} className="mt-4 space-y-3">
          <label htmlFor={feedbackId} className="block text-sm font-medium text-text">Your feedback</label>
          <textarea id={feedbackId} value={text} onChange={(event) => { setText(event.target.value); setSaved(false); }} disabled={posting} maxLength={4000} rows={4} className="w-full resize-y rounded-control border border-line-2 bg-surface px-3 py-2 text-sm font-normal" placeholder="Add the missing context or describe the next step…" />
          {error ? <ErrorBox title="Feedback not saved" description={error} /> : null}
          <div className="flex flex-wrap items-center gap-3"><button type="submit" disabled={posting || !text.trim()} className="btn-primary rounded-control px-4 py-2 text-sm font-medium disabled:opacity-50">{posting ? 'Saving…' : 'Save feedback'}</button><p className="text-xs text-text-3" role="status">{saved ? 'Feedback saved to the task.' : `${text.length} / 4000`}</p></div>
        </form> : data?.comments_supported === false ? <p className="mt-3 text-sm text-text-3">Feedback is unavailable for this board format.</p> : null}
      </section>
    </div> : null}
  </Sheet>;
}
