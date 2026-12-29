import type { TeamRun, TeamTask, TaskSchedule } from '../../team-api';

export const LANES = [
  { id: 'proposed', label: 'Proposed', note: 'Drafts and ideas to consider', tone: 'slate' },
  { id: 'next', label: 'Up next', note: 'Planned or waiting to start', tone: 'blue' },
  { id: 'working', label: 'In progress', note: 'Being worked on', tone: 'violet' },
  { id: 'attention', label: 'Needs you', note: 'Review or unblock', tone: 'amber' },
  { id: 'done', label: 'Done', note: 'Completed work', tone: 'emerald' },
] as const;
export type Lane = (typeof LANES)[number]['id'] | 'other' | 'archived';

export function taskLane(task: TeamTask): Lane {
  return task.is_draft ? 'proposed' : laneFor(task.status);
}

export function taskStage(task: TeamTask): string {
  if (task.is_draft) return 'Draft';
  if (task.status === 'scheduled') return 'On hold';
  if (task.status === 'ready') return 'Queued';
  if (task.status === 'todo') return 'Waiting for dependencies';
  if (task.status === 'running') return 'Agent working';
  if (task.status === 'review') return 'Awaiting review';
  if (task.status === 'blocked') return 'Blocked';
  if (task.status === 'done') return 'Completed';
  return task.status ?? 'Unknown';
}

/** A successful run with failed checks or review concerns still needs attention. */
export function laneFor(status?: string | null, run?: TeamRun): Lane {
  if (run && (run.needs_human || run.review_stale || (run.review_blocking_count ?? 0) > 0 || (run.tests_failed ?? 0) > 0 || ['request_changes', 'reject'].includes(run.review_verdict ?? ''))) return 'attention';
  if (run && ['done', 'success', 'succeeded', 'completed'].includes((status ?? '').toLowerCase()) && ['medium', 'high'].includes(run.risk ?? '') && !run.has_review) return 'attention';
  switch ((status ?? '').trim().toLowerCase()) {
    case 'triage': case 'backlog': case 'proposed': return 'proposed';
    case 'todo': case 'scheduled': case 'ready': case 'pending': case 'queued': return 'next';
    case 'running': case 'in_progress': return 'working';
    case 'review': case 'blocked': case 'budget_blocked': case 'failed': case 'error': case 'timeout': case 'rejected': return 'attention';
    case 'done': case 'success': case 'succeeded': case 'completed': return 'done';
    case 'archived': case 'cancelled': case 'canceled': return 'archived';
    default: return 'other';
  }
}

/** Structured briefs are stored in the card body; show the objective, not JSON. */
export function taskBody(body?: string | null): { objective: string; acceptance: string[]; schedule?: TaskSchedule } {
  if (!body) return { objective: '', acceptance: [] };
  const match = body.match(/```json\s*([\s\S]*?)```/);
  if (match) {
    try {
      const value = JSON.parse(match[1]);
      if (value && typeof value === 'object' && typeof value.objective === 'string') {
        return { objective: value.objective, acceptance: Array.isArray(value.acceptance) ? value.acceptance.filter((v: unknown): v is string => typeof v === 'string') : [], ...(value.schedule && ['off_peak', 'anytime'].includes(value.schedule.mode) ? { schedule: value.schedule } : {}) };
      }
    } catch { /* Keep an unreadable brief available as written. */ }
  }
  return { objective: body, acceptance: [] };
}
