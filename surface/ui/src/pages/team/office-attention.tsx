import React, { useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { ChevronRight, Inbox } from 'lucide-react';
import type { TeamTask } from '../../team-api';
import { Sheet } from './common';
import type { TaskDraft } from './new-task';
import { officeJson } from './office-api';
import { FLOORS, blockedTaskAttention, workerFor, type AttentionItem, type Worker } from './office-model';

const GROUPS: { kind: AttentionItem['kind']; label: string }[] = [
  { kind: 'task', label: 'Work stopped until you answer' },
  { kind: 'decisions', label: 'Decisions that block a build' },
  { kind: 'turn', label: 'Replies that failed' },
  { kind: 'recommendation', label: 'Suggestions, when you have a moment' },
];

/** Everything waiting on the founder, across every floor. Falls back to blocked tasks. */
export function useAttention(demo: boolean, tasks: TeamTask[]) {
  const query = useQuery({
    queryKey: ['team', 'office-attention'],
    enabled: !demo,
    refetchInterval: 15_000,
    retry: false,
    queryFn: () => officeJson<{ items?: AttentionItem[] }>('/api/team/office/attention'),
  });
  const items = !demo && query.data?.items ? query.data.items : blockedTaskAttention(tasks);
  return { items, partial: !demo && query.isError, refetch: query.refetch };
}

export function AttentionButton({ items, unknown, onOpen }: { items: AttentionItem[]; unknown: boolean; onOpen: () => void }) {
  // Optional suggestions never turn the button urgent or inflate its number.
  const urgent = items.filter((i) => i.kind !== 'recommendation').length;
  return (
    <button type="button" className={`office-button office-attention-button ${urgent ? 'is-urgent' : ''}`} onClick={onOpen} title="Everything waiting on you (I)">
      <Inbox size={13} /> Needs you <b>{unknown && !items.length ? '?' : urgent}</b>
    </button>
  );
}

export function AttentionSheet({ open, items, partial, demo, onClose, onOpenTask, onGoToWorker, onTalk, onPlanTask, onChanged }: {
  open: boolean;
  items: AttentionItem[];
  partial: boolean;
  demo: boolean;
  onClose: () => void;
  onOpenTask: (task: TeamTask) => void;
  onGoToWorker: (worker: Worker) => void;
  onTalk: (worker: Worker) => void;
  onPlanTask: (draft: TaskDraft) => void;
  onChanged: () => void;
}) {
  const qc = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const dismiss = async (recId: string) => {
    setError(null);
    try {
      await officeJson(`/api/team/office/recommendations/${encodeURIComponent(recId)}`, { method: 'POST', body: JSON.stringify({ status: 'dismissed' }) });
      await qc.invalidateQueries({ queryKey: ['team', 'office-recs'] });
      onChanged();
    } catch (e) { setError(e instanceof Error ? e.message : String(e)); }
  };

  const urgent = items.filter((i) => i.kind !== 'recommendation').length;
  return (
    <Sheet open={open} title={`Needs you · ${urgent}`} onClose={onClose}>
      <div className="office-attention">
        {partial ? <p className="office-attention-note">Only blocked tasks are shown: the full queue could not be read.</p> : null}
        {error ? <p className="office-attention-note" role="alert">{error}</p> : null}
        {!items.length ? <p className="office-attention-empty">Nothing is waiting on you.</p> : null}
        {GROUPS.map((group) => {
          const rows = items.filter((i) => i.kind === group.kind);
          if (!rows.length) return null;
          return (
            <section key={group.kind} aria-label={group.label}>
              <h3>{group.label}<span>{rows.length}</span></h3>
              {rows.map((item) => {
                const worker = workerFor(item.profile, item.project);
                const floor = FLOORS.find((f) => f.id === worker?.floor);
                const where = [worker?.label ?? item.profile, floor?.name ?? item.project].filter(Boolean).join(' · ');
                return (
                  <article key={item.id}>
                    <small>{where}</small>
                    <strong>{item.title}</strong>
                    {item.detail ? <p>{item.detail}</p> : null}
                    <div>
                      {item.kind === 'task' ? (
                        <button type="button" className="action-button" disabled={demo || !item.board} onClick={() => onOpenTask({ id: item.task_id!, board: item.board })}>Answer<ChevronRight size={13} /></button>
                      ) : null}
                      {item.kind === 'decisions' ? (
                        <Link className="action-button" to={`/projects/${encodeURIComponent(item.project!)}/decisions`}>Decide<ChevronRight size={13} /></Link>
                      ) : null}
                      {item.kind === 'turn' && worker ? (
                        <button type="button" className="action-button" onClick={() => onTalk(worker)}>Open conversation<ChevronRight size={13} /></button>
                      ) : null}
                      {item.kind === 'recommendation' ? (
                        <>
                          <button type="button" className="action-button" onClick={() => onPlanTask({ project: item.project ?? '', assignee: item.profile ?? '', title: item.title, objective: item.detail ?? item.title })}>Make a task</button>
                          <button type="button" className="office-attention-quiet" disabled={demo} onClick={() => void dismiss(item.rec_id!)}>Dismiss</button>
                        </>
                      ) : null}
                      {worker ? <button type="button" className="office-attention-quiet" onClick={() => onGoToWorker(worker)}>Go to desk</button> : null}
                    </div>
                  </article>
                );
              })}
            </section>
          );
        })}
      </div>
    </Sheet>
  );
}
