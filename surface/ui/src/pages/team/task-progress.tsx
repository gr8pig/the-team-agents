import React from 'react';
import type { TeamTask } from '../../team-api';
import { taskStage } from '../work/board-model';
import { fmtRelative, statusLabel } from './common';

export function TaskProgress({ task, compact = false }: { task: TeamTask; compact?: boolean }) {
  const steps = ['Draft', 'Queued', 'Working', 'Completed'];
  const stage = task.is_draft || ['triage', 'backlog', 'proposed'].includes(task.status ?? '') ? 0 : ['done', 'completed', 'success'].includes(task.status ?? '') ? 3 : task.latest_run || ['running', 'review'].includes(task.status ?? '') ? 2 : ['todo', 'ready', 'queued', 'pending'].includes(task.status ?? '') ? 1 : 0;
  const current = taskStage(task);
  return <div className="mt-3" aria-label={`Task progress: ${current}`}>
    {task.status !== 'archived' ? <ol className="grid grid-cols-4 gap-1.5" aria-label="Recorded stages">
      {steps.map((step, i) => <li key={step} aria-current={i === stage ? 'step' : undefined} className="min-w-0"><div className={`h-1 rounded-chip ${i <= stage ? 'bg-primary' : 'bg-line-2'}`} />{!compact ? <span className={`mt-1 block text-[11px] ${i === stage ? 'font-medium text-text' : 'text-text-3'}`}>{i === stage ? current : step}</span> : null}</li>)}
    </ol> : null}
    {task.latest_run?.last_heartbeat_at && task.status === 'running' ? <p className="mt-2 text-xs text-text-2">Agent heartbeat {fmtRelative(task.latest_run.last_heartbeat_at)}</p> : task.activity ? <p className="mt-2 text-xs text-text-2">{task.is_draft ? 'Draft saved' : statusLabel(task.activity.kind)} · {fmtRelative(task.activity.created_at)}</p> : null}
    {task.blocked_reason && !task.is_draft ? <p className="mt-2 rounded-control border-l-2 border-warning bg-surface-2 p-2 text-xs leading-5 text-text">{task.blocked_reason}</p> : null}
  </div>;
}
