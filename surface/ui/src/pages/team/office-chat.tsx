import React, { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle, Check, Copy, GitBranch, Mail, MessageSquare, Plus, RefreshCw, Send, Sparkles, Users, X,
} from 'lucide-react';
import { fmtRelative } from './common';
import type { TaskDraft } from './new-task';

export type WorkerPersona = {
  id: string;
  title: string;
  floor?: string;
  project?: string | null;
  focus_tags?: string[];
  voice?: string;
  skills?: string[];
  collaborators?: string[];
  github?: { repo?: string | null; access?: string; local_mirror?: string };
  starter_prompts?: string[];
  reasoning_engine?: string;
};

export type GuardStatus = { status: string; reason?: string; action?: string };

export type ReasoningStatus = {
  ok: boolean;
  engine?: string;
  guard?: GuardStatus;
  daily_turns_used?: number;
  daily_turn_cap?: number;
  daily_turns_remaining?: number;
  active?: Array<{ id: string; kind: string; profile: string; ref_id: string; started_at: string }>;
  queued?: Array<{ id: string; kind: string; profile: string; ref_id: string }>;
  queued_count?: number;
};

type ThreadMessage = {
  id: string;
  profile: string;
  from: string;
  text: string;
  meta?: { engine?: string; model?: string; origin?: string; duration_ms?: number };
  ts: string;
};

type ThreadPayload = {
  ok: boolean;
  profile?: string;
  running?: boolean;
  queued?: boolean;
  messages?: ThreadMessage[];
  last_turn?: { id: string; status: string; error?: string };
  guard?: GuardStatus;
  daily_turns_used?: number;
  daily_turn_cap?: number;
  error?: string;
};

type MeetingSummary = {
  id: string;
  kind: 'consult' | 'meeting' | 'squad';
  title: string;
  topic: string;
  participants: string[];
  synthesize_by?: string | null;
  status: string;
  created_by: string;
  entry_count: number;
  updated_at: string;
};

type MeetingDetail = MeetingSummary & {
  entries: Array<{ id: string; speaker: string; role: string; text: string; dissent: boolean; ts: string }>;
};

type IntakeAttachment = {
  filename: string;
  mime_type?: string;
  size?: number;
  extracted_text?: string;
  note?: string;
};

type IntakeItem = {
  id: string;
  source: string;
  project: string;
  assigned_profile: string;
  sender: string;
  subject: string;
  received_at: string;
  snippet: string;
  body_excerpt: string;
  attachments?: IntakeAttachment[];
  squad_meeting_id?: string;
  status: string;
  triage_summary: string;
  recommended_actions: Array<{ title?: string; category?: string; rationale?: string; next_step?: string }>;
  draft_reply: string;
};

type Recommendation = {
  id: string;
  profile: string;
  project: string | null;
  category: string;
  title: string;
  rationale: string;
  next_step: string;
  source_ref: string;
  status: string;
  created_at: string;
};

async function fetchJson<T>(url: string, init?: RequestInit): Promise<T> {
  const res = await fetch(url, {
    headers: { Accept: 'application/json', ...(init?.body ? { 'Content-Type': 'application/json' } : {}) },
    ...init,
  });
  return res.json() as Promise<T>;
}

export function useOfficePersonas(demo: boolean) {
  return useQuery({
    queryKey: ['team', 'office-personas'],
    enabled: !demo,
    staleTime: 60_000,
    retry: false,
    queryFn: () => fetchJson<{ ok: boolean; workers?: Record<string, WorkerPersona>; guard?: GuardStatus }>('/api/team/office/personas'),
  });
}

export function useReasoningStatus(demo: boolean) {
  return useQuery({
    queryKey: ['team', 'office-reasoning-status'],
    enabled: !demo,
    refetchInterval: 4_000,
    retry: false,
    queryFn: () => fetchJson<ReasoningStatus>('/api/team/office/reasoning/status'),
  });
}

export function WorkerPersonaCard({ profile, demo }: { profile: string; demo: boolean }) {
  const personas = useOfficePersonas(demo);
  const p = personas.data?.workers?.[profile];
  if (demo || !p) return null;
  return (
    <section className="office-memory-layer" aria-label="Persona and skills" style={{ marginTop: 12 }}>
      <span className="office-kicker">PERSONA & SKILLS · CLAUDE PRO</span>
      <h3 style={{ marginBottom: 4 }}>{p.title}</h3>
      {p.voice ? <p style={{ fontSize: 12, color: 'var(--text-2)', marginBottom: 8 }}>{p.voice}</p> : null}
      {p.focus_tags?.length ? (
        <div style={{ display: 'flex', flexWrap: 'wrap', gap: 4, marginBottom: 8 }}>
          {p.focus_tags.map((tag) => (
            <span key={tag} style={{ fontSize: 11, padding: '2px 7px', borderRadius: 99, background: 'var(--surface-2)', border: '1px solid var(--line)' }}>
              {tag}
            </span>
          ))}
        </div>
      ) : null}
      {p.skills?.length ? (
        <ul style={{ margin: '0 0 8px 16px', padding: 0, fontSize: 12, lineHeight: 1.5, color: 'var(--text-2)' }}>
          {p.skills.map((skill) => <li key={skill}>{skill}</li>)}
        </ul>
      ) : null}
      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 10, fontSize: 11, color: 'var(--text-3)' }}>
        <span><Sparkles size={11} style={{ display: 'inline', verticalAlign: '-1px' }} /> {p.reasoning_engine ?? 'Claude Pro (claude -p)'}</span>
        {p.github?.repo ? (
          <span><GitBranch size={11} style={{ display: 'inline', verticalAlign: '-1px' }} /> {p.github.repo} ({p.github.access})</span>
        ) : (
          <span><GitBranch size={11} style={{ display: 'inline', verticalAlign: '-1px' }} /> {p.github?.access ?? 'local-only'}</span>
        )}
      </div>
      {p.collaborators?.length ? (
        <small style={{ display: 'block', marginTop: 6 }}>Frequent collaborators · {p.collaborators.join(', ')}</small>
      ) : null}
    </section>
  );
}

export function OfficeWorkerChat({
  profile,
  label,
  project,
  onPlanTask,
}: {
  profile: string;
  label: string;
  project: string | null;
  onPlanTask: (draft: TaskDraft) => void;
}) {
  const qc = useQueryClient();
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const personas = useOfficePersonas(false);
  const persona = personas.data?.workers?.[profile];
  const thread = useQuery({
    queryKey: ['team', 'office-thread', profile],
    refetchInterval: (q) => (q.state.data?.running || q.state.data?.queued ? 2_500 : 10_000),
    retry: false,
    queryFn: () => fetchJson<ThreadPayload>(`/api/team/office/threads/${encodeURIComponent(profile)}`),
  });

  const data = thread.data;
  const active = Boolean(data?.running || data?.queued);
  const held = data?.guard?.status === 'held';

  const send = async (override?: string) => {
    const body = (override ?? text).trim();
    if (!body || busy || active) return;
    setBusy(true);
    setErr(null);
    try {
      const res = await fetchJson<{ ok: boolean; error?: string }>(`/api/team/office/threads/${encodeURIComponent(profile)}`, {
        method: 'POST',
        body: JSON.stringify({ text: body }),
      });
      if (!res.ok) throw new Error(res.error || 'Could not queue message.');
      if (!override) setText('');
      await qc.invalidateQueries({ queryKey: ['team', 'office-thread', profile] });
      await qc.invalidateQueries({ queryKey: ['team', 'office-reasoning-status'] });
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const triggerCheckin = async () => {
    setBusy(true);
    setErr(null);
    try {
      const res = await fetchJson<{ ok: boolean; error?: string }>('/api/team/office/proactive', {
        method: 'POST',
        body: JSON.stringify({ profile, requested_by: 'founder' }),
      });
      if (!res.ok) throw new Error(res.error || 'Could not queue check-in.');
      await qc.invalidateQueries({ queryKey: ['team', 'office-thread', profile] });
      await qc.invalidateQueries({ queryKey: ['team', 'office-reasoning-status'] });
    } catch (e) {
      setErr(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const prompts = persona?.starter_prompts?.length
    ? persona.starter_prompts
    : [
        `What should we prioritize on ${label} right now for outreach and follow-up?`,
        'Check your open items and recommend 2 concrete next actions.',
        'Which colleague should we consult on our current blocker?',
      ];

  return (
    <div className="space-y-4">
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', flexWrap: 'wrap', gap: 8, fontSize: 12, color: 'var(--text-3)' }}>
        <span>
          <Sparkles size={12} style={{ display: 'inline', verticalAlign: '-1px' }} /> Claude Pro (`claude -p`)
          {typeof data?.daily_turns_used === 'number' ? ` · ${data.daily_turns_used}/${data.daily_turn_cap} turns today` : ''}
        </span>
        <button type="button" className="action-button" disabled={busy || active || held} onClick={() => void triggerCheckin()}>
          <RefreshCw size={12} /> Proactive check-in
        </button>
      </div>

      {held ? (
        <div className="office-input-needed" role="alert">
          <h3><AlertTriangle size={13} style={{ display: 'inline' }} /> Claude Pro hold active</h3>
          <p>{data?.guard?.reason || 'Subscription limit or login check required on your VPS.'} ({data?.guard?.action || 'Owner review required'})</p>
        </div>
      ) : null}

      <ol style={{ listStyle: 'none', margin: 0, padding: 0, maxHeight: '24rem', overflowY: 'auto', display: 'grid', gap: 8 }}>
        {thread.isLoading ? (
          <li className="office-muted">Loading conversation…</li>
        ) : !data?.messages?.length ? (
          <li className="office-muted">No messages with {label} yet. Ask a question or pick a starter prompt below.</li>
        ) : (
          data.messages.map((m) => {
            const mine = m.from === 'founder';
            return (
              <li
                key={m.id}
                style={{
                  border: '1px solid var(--line)',
                  borderRadius: 10,
                  padding: '10px 12px',
                  background: mine ? 'var(--surface-2)' : 'var(--surface)',
                  fontSize: 13,
                }}
              >
                <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, fontSize: 11, color: 'var(--text-3)', marginBottom: 4 }}>
                  <strong style={{ color: 'var(--text)' }}>
                    {mine ? 'Founder' : label}
                    {m.meta?.origin === 'proactive' ? ' · Proactive check-in' : m.meta?.origin === 'intake_triage' ? ' · Email triage' : ''}
                  </strong>
                  <span>{fmtRelative(m.ts)}</span>
                </div>
                <div style={{ whiteSpace: 'pre-wrap', lineHeight: 1.55, color: 'var(--text)' }}>{m.text}</div>
                {!mine ? (
                  <div style={{ marginTop: 8, display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                    <button
                      type="button"
                      className="action-button"
                      onClick={() => onPlanTask({ project: project ?? '', assignee: profile, title: `Follow-up from ${label}`, objective: m.text.slice(0, 600) })}
                    >
                      <Plus size={12} /> Draft task from reply
                    </button>
                  </div>
                ) : null}
              </li>
            );
          })
        )}
        {active ? (
          <li className="office-muted" style={{ padding: '8px 10px', fontSize: 12 }}>
            ✦ {label} is {data?.running ? 'thinking with Claude Pro…' : 'queued for Claude Pro…'}
          </li>
        ) : null}
      </ol>

      {data?.last_turn?.status === 'failed' && data.last_turn.error ? (
        <p className="office-error" style={{ fontSize: 12 }}>Last turn failed: {data.last_turn.error}</p>
      ) : null}

      <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
        {prompts.slice(0, 3).map((prompt) => (
          <button key={prompt} type="button" className="action-button" style={{ fontSize: 11 }} disabled={busy || active} onClick={() => setText(prompt)}>
            {prompt}
          </button>
        ))}
      </div>

      <div style={{ display: 'flex', gap: 8 }}>
        <textarea
          aria-label={`Message ${label}`}
          value={text}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) void send(); }}
          rows={2}
          placeholder={`Message ${label} (uses Claude Pro · ⌘↵ to send)…`}
          style={{ flex: 1, padding: '8px 10px', borderRadius: 8, border: '1px solid var(--line)', background: 'var(--surface-2)', color: 'var(--text)', fontSize: 13 }}
        />
        <button type="button" className="office-primary" disabled={!text.trim() || busy || active || held} onClick={() => void send()}>
          <Send size={13} /> {busy ? 'Sending…' : 'Send'}
        </button>
      </div>
      {err ? <p className="office-error" style={{ fontSize: 12 }}>{err}</p> : null}
    </div>
  );
}

export function OfficeMeetingsAndActions({
  projectId,
  demo,
  onPlanTask,
  onMeetingStarted,
}: {
  projectId: string | null;
  demo: boolean;
  onPlanTask?: (draft: TaskDraft) => void;
  onMeetingStarted?: (participants: string[]) => void;
}) {
  const qc = useQueryClient();
  const [panel, setPanel] = useState<'intake' | 'actions' | 'meetings'>(projectId === 'lumen' ? 'intake' : 'actions');
  const [selectedMeeting, setSelectedMeeting] = useState<string | null>(null);
  const [kind, setKind] = useState<'consult' | 'meeting'>('consult');
  const [chosen, setChosen] = useState<string[]>(projectId && projectId !== 'chief' ? [projectId, 'chief'] : ['lumen', 'chief']);
  const [topic, setTopic] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);

  const personas = useOfficePersonas(demo);
  const status = useReasoningStatus(demo);
  const workerIds = Object.keys(personas.data?.workers ?? {});

  const meetings = useQuery({
    queryKey: ['team', 'office-meetings'],
    enabled: !demo,
    refetchInterval: 6_000,
    retry: false,
    queryFn: () => fetchJson<{ ok: boolean; meetings?: MeetingSummary[] }>('/api/team/office/meetings'),
  });

  const meetingDetail = useQuery({
    queryKey: ['team', 'office-meeting', selectedMeeting],
    enabled: !demo && Boolean(selectedMeeting),
    refetchInterval: 3_500,
    retry: false,
    queryFn: () => fetchJson<{ ok: boolean; meeting?: MeetingDetail }>(`/api/team/office/meetings/${encodeURIComponent(selectedMeeting!)}`),
  });

  const recs = useQuery({
    queryKey: ['team', 'office-recs', projectId ?? 'all'],
    enabled: !demo,
    refetchInterval: 10_000,
    retry: false,
    queryFn: () => fetchJson<{ ok: boolean; recommendations?: Recommendation[] }>(
      `/api/team/office/recommendations?${new URLSearchParams({ ...(projectId ? { project: projectId } : {}), status: 'open' })}`,
    ),
  });

  const intake = useQuery({
    queryKey: ['team', 'office-intake', projectId ?? 'all'],
    enabled: !demo,
    refetchInterval: 15_000,
    retry: false,
    queryFn: () => fetchJson<{ ok: boolean; items?: IntakeItem[] }>(
      `/api/team/office/intake?${new URLSearchParams(projectId === 'lumen' ? { project: 'lumen' } : {})}`,
    ),
  });

  if (demo) return null;

  const toggleParticipant = (id: string) => {
    setChosen((prev) => {
      if (prev.includes(id)) return prev.filter((x) => x !== id);
      const max = kind === 'consult' ? 2 : 4;
      return prev.length >= max ? [...prev.slice(1), id] : [...prev, id];
    });
  };

  const launchMeeting = async (e: React.FormEvent) => {
    e.preventDefault();
    if (chosen.length < 2 || !topic.trim() || submitting) return;
    setSubmitting(true);
    setNotice(null);
    try {
      const res = await fetchJson<{ ok: boolean; meeting_id?: string; error?: string }>('/api/team/office/meetings', {
        method: 'POST',
        body: JSON.stringify({
          kind,
          participants: chosen,
          topic: topic.trim(),
          synthesize_by: kind === 'meeting' ? 'chief' : null,
        }),
      });
      if (!res.ok) throw new Error(res.error || 'Could not start meeting.');
      setTopic('');
      if (res.meeting_id) setSelectedMeeting(res.meeting_id);
      onMeetingStarted?.(chosen);
      setNotice(`Queued ${kind === 'consult' ? 'peer consult' : 'boardroom meeting'} for ${chosen.join(' + ')}.`);
      await qc.invalidateQueries({ queryKey: ['team', 'office-meetings'] });
      await qc.invalidateQueries({ queryKey: ['team', 'office-reasoning-status'] });
    } catch (err) {
      setNotice(err instanceof Error ? err.message : String(err));
    } finally {
      setSubmitting(false);
    }
  };

  const updateRec = async (id: string, nextStatus: 'accepted' | 'dismissed') => {
    await fetchJson(`/api/team/office/recommendations/${encodeURIComponent(id)}`, {
      method: 'POST',
      body: JSON.stringify({ status: nextStatus }),
    });
    await qc.invalidateQueries({ queryKey: ['team', 'office-recs'] });
  };

  const retriage = async (id: string) => {
    await fetchJson(`/api/team/office/intake/${encodeURIComponent(id)}/triage`, { method: 'POST', body: '{}' });
    await qc.invalidateQueries({ queryKey: ['team', 'office-intake'] });
    await qc.invalidateQueries({ queryKey: ['team', 'office-reasoning-status'] });
  };

  const mobilizeSquad = async (id: string) => {
    const res = await fetchJson<{ ok: boolean; meeting_id?: string; participants?: string[] }>(
      `/api/team/office/intake/${encodeURIComponent(id)}/mobilize`,
      { method: 'POST', body: '{}' },
    );
    if (res.ok && res.meeting_id) {
      setSelectedMeeting(res.meeting_id);
      setPanel('meetings');
      if (res.participants?.length) onMeetingStarted?.(['lumen', ...res.participants]);
    }
    await qc.invalidateQueries({ queryKey: ['team', 'office-intake'] });
    await qc.invalidateQueries({ queryKey: ['team', 'office-meetings'] });
    await qc.invalidateQueries({ queryKey: ['team', 'office-reasoning-status'] });
  };

  const openRecs = recs.data?.recommendations ?? [];
  const intakeItems = intake.data?.items ?? [];
  const meetingList = meetings.data?.meetings ?? [];
  const guard = status.data?.guard;

  return (
    <section className="office-ideas" aria-label="Claude Pro Office Collaboration" style={{ marginTop: 18 }}>
      <header className="office-ideas-head">
        <div className="office-ideas-title">
          <span className="office-kicker"><Sparkles size={11} /> CLAUDE PRO OFFICE ENGINE</span>
          <h2>
            Collaboration & Action Hub
            {status.data?.active?.length ? (
              <small style={{ marginLeft: 8, fontSize: 12, fontWeight: 500 }}>
                · {status.data.active[0].profile} thinking…
              </small>
            ) : null}
          </h2>
        </div>
        <div className="office-ideas-head-actions">
          <span style={{ fontSize: 11, color: 'var(--text-3)' }}>
            Guard: <strong>{guard?.status ?? '…'}</strong>
            {typeof status.data?.daily_turns_used === 'number' ? ` · ${status.data.daily_turns_used}/${status.data.daily_turn_cap} turns` : ''}
          </span>
          <div className="office-ideas-scope" role="group" aria-label="Office collaboration tabs">
            <button type="button" className="office-ideas-scope-btn" aria-pressed={panel === 'actions'} onClick={() => setPanel('actions')}>
              Recommended ({openRecs.length})
            </button>
            <button type="button" className="office-ideas-scope-btn" aria-pressed={panel === 'intake'} onClick={() => setPanel('intake')}>
              <Mail size={12} style={{ display: 'inline', verticalAlign: '-1px' }} /> Email intake ({intakeItems.length})
            </button>
            <button type="button" className="office-ideas-scope-btn" aria-pressed={panel === 'meetings'} onClick={() => setPanel('meetings')}>
              <Users size={12} style={{ display: 'inline', verticalAlign: '-1px' }} /> Consults & Meetings ({meetingList.length})
            </button>
          </div>
        </div>
      </header>

      <div style={{ padding: '14px 18px' }}>
        {panel === 'actions' ? (
          openRecs.length === 0 ? (
            <p className="office-muted">No open recommendations yet. Workers generate outreach, marketing & delivery recommendations during chats, email triage, and periodic check-ins.</p>
          ) : (
            <div style={{ display: 'grid', gap: 10 }}>
              {openRecs.map((rec) => (
                <article key={rec.id} style={{ border: '1px solid var(--line)', borderRadius: 10, padding: 12, background: 'var(--surface)' }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', gap: 8, alignItems: 'center', marginBottom: 4 }}>
                    <div>
                      <span style={{ fontSize: 10, textTransform: 'uppercase', letterSpacing: '.06em', padding: '2px 6px', borderRadius: 99, background: 'var(--surface-2)', marginRight: 6 }}>
                        {rec.category}
                      </span>
                      <strong style={{ fontSize: 14 }}>{rec.title}</strong>
                    </div>
                    <small style={{ color: 'var(--text-3)' }}>{rec.profile} · {fmtRelative(rec.created_at)}</small>
                  </div>
                  <p style={{ margin: '4px 0', fontSize: 13, color: 'var(--text-2)' }}>{rec.rationale}</p>
                  {rec.next_step ? <p style={{ margin: '4px 0 8px', fontSize: 12, color: 'var(--text)' }}><strong>Next step:</strong> {rec.next_step}</p> : null}
                  <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                    {onPlanTask ? (
                      <button
                        type="button"
                        className="office-button"
                        onClick={() => onPlanTask({ project: rec.project ?? projectId ?? 'lumen', assignee: rec.profile, title: rec.title, objective: `${rec.rationale}\n\nNext step: ${rec.next_step}` })}
                      >
                        <Plus size={12} /> Draft Kanban task
                      </button>
                    ) : null}
                    <button type="button" className="action-button" onClick={() => void updateRec(rec.id, 'accepted')}><Check size={12} /> Mark accepted</button>
                    <button type="button" className="action-button" onClick={() => void updateRec(rec.id, 'dismissed')}><X size={12} /> Dismiss</button>
                  </div>
                </article>
              ))}
            </div>
          )
        ) : panel === 'intake' ? (
          intakeItems.length === 0 ? (
            <p className="office-muted">No intake emails recorded yet. Items appear here when a read-only intake feed is configured on the server.</p>
          ) : (
            <div style={{ display: 'grid', gap: 12 }}>
              {intakeItems.map((item) => (
                <article key={item.id} style={{ border: '1px solid var(--line)', borderRadius: 10, padding: 14, background: 'var(--surface)' }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', flexWrap: 'wrap', gap: 8, marginBottom: 6 }}>
                    <div>
                      <strong style={{ fontSize: 14 }}>{item.subject}</strong>
                      <div style={{ fontSize: 12, color: 'var(--text-3)' }}>{item.sender} · {fmtRelative(item.received_at)} · status: <strong>{item.status}</strong></div>
                    </div>
                    <div style={{ display: 'flex', gap: 6, flexWrap: 'wrap' }}>
                      <button type="button" className="office-button" onClick={() => void mobilizeSquad(item.id)}>
                        <Users size={12} /> Start squad discussion
                      </button>
                      {item.squad_meeting_id ? (
                        <button type="button" className="action-button" onClick={() => { setSelectedMeeting(item.squad_meeting_id!); setPanel('meetings'); }}>
                          View squad workstream →
                        </button>
                      ) : null}
                      <button type="button" className="action-button" disabled={item.status === 'triaging'} onClick={() => void retriage(item.id)}>
                        <RefreshCw size={12} /> {item.status === 'triaging' ? 'Triaging…' : 'Triage'}
                      </button>
                    </div>
                  </div>
                  {item.attachments?.length ? (
                    <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6, marginBottom: 8 }}>
                      {item.attachments.map((att, idx) => (
                        <span key={idx} style={{ fontSize: 11, padding: '2px 8px', borderRadius: 99, background: 'var(--surface-2)', border: '1px solid var(--line)' }}>
                          📎 {att.filename}{att.extracted_text ? ' (text extracted)' : att.note ? ` · ${att.note}` : ''}
                        </span>
                      ))}
                    </div>
                  ) : null}
                  {item.triage_summary ? (
                    <div style={{ padding: '8px 10px', borderRadius: 8, background: 'var(--surface-2)', marginBottom: 8, fontSize: 13 }}>
                      <strong>Claude Pro summary:</strong>
                      <p style={{ margin: '4px 0 0', whiteSpace: 'pre-wrap' }}>{item.triage_summary}</p>
                    </div>
                  ) : (
                    <p style={{ fontSize: 12, color: 'var(--text-2)' }}>{item.snippet}</p>
                  )}
                  {item.draft_reply ? (
                    <details style={{ marginTop: 8 }}>
                      <summary style={{ cursor: 'pointer', fontSize: 12, fontWeight: 600 }}>Draft reply (never sent automatically)</summary>
                      <pre style={{ whiteSpace: 'pre-wrap', fontFamily: 'inherit', fontSize: 12, padding: 10, background: 'var(--surface-2)', borderRadius: 8, marginTop: 6 }}>{item.draft_reply}</pre>
                      <button
                        type="button"
                        className="action-button"
                        onClick={() => { void navigator.clipboard?.writeText(item.draft_reply); setCopiedId(item.id); setTimeout(() => setCopiedId(null), 2000); }}
                      >
                        <Copy size={12} /> {copiedId === item.id ? 'Copied' : 'Copy draft reply'}
                      </button>
                    </details>
                  ) : null}
                  {item.recommended_actions?.length ? (
                    <div style={{ marginTop: 8, display: 'grid', gap: 4 }}>
                      <small style={{ fontWeight: 600 }}>Extracted tasks ({item.recommended_actions.length}):</small>
                      {item.recommended_actions.map((a, idx) => (
                        <div key={idx} style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 8, fontSize: 12 }}>
                          <span>• <strong>{a.title}</strong> — {a.next_step || a.rationale}</span>
                          {onPlanTask && a.title ? (
                            <button type="button" className="action-button" onClick={() => onPlanTask({ project: item.project, assignee: item.assigned_profile, title: a.title!, objective: a.next_step || a.rationale || '' })}>
                              <Plus size={11} /> Draft task
                            </button>
                          ) : null}
                        </div>
                      ))}
                    </div>
                  ) : null}
                </article>
              ))}
            </div>
          )
        ) : (
          <div style={{ display: 'grid', gap: 16 }}>
            <form onSubmit={launchMeeting} style={{ border: '1px solid var(--line)', borderRadius: 10, padding: 12, background: 'var(--surface-2)', display: 'grid', gap: 10 }}>
              <div style={{ display: 'flex', gap: 8, alignItems: 'center', flexWrap: 'wrap' }}>
                <strong style={{ fontSize: 13 }}>Start a real worker-to-worker discussion:</strong>
                <button type="button" className="office-ideas-scope-btn" aria-pressed={kind === 'consult'} onClick={() => { setKind('consult'); setChosen((c) => c.slice(0, 2)); }}>
                  2-Worker Peer Consult
                </button>
                <button type="button" className="office-ideas-scope-btn" aria-pressed={kind === 'meeting'} onClick={() => setKind('meeting')}>
                  Boardroom Meeting (2–4 + Chief synthesis)
                </button>
              </div>
              <div style={{ display: 'flex', flexWrap: 'wrap', gap: 6 }}>
                {workerIds.map((id) => (
                  <button
                    key={id}
                    type="button"
                    className="office-ideas-scope-btn"
                    aria-pressed={chosen.includes(id)}
                    onClick={() => toggleParticipant(id)}
                  >
                    {id}
                  </button>
                ))}
              </div>
              <div style={{ display: 'flex', gap: 8 }}>
                <input
                  value={topic}
                  onChange={(e) => setTopic(e.target.value)}
                  placeholder="Topic for colleagues to debate (e.g. 'Launch plan and next priorities')…"
                  style={{ flex: 1, padding: '8px 10px', borderRadius: 8, border: '1px solid var(--line)', background: 'var(--surface)', color: 'var(--text)', fontSize: 13 }}
                />
                <button type="submit" className="office-primary" disabled={chosen.length < 2 || !topic.trim() || submitting}>
                  <MessageSquare size={13} /> {submitting ? 'Starting…' : `Run (${chosen.length})`}
                </button>
              </div>
              {notice ? <small style={{ color: 'var(--text-2)' }}>{notice}</small> : null}
            </form>

            <div style={{ display: 'grid', gridTemplateColumns: selectedMeeting ? 'minmax(220px, 1fr) 2fr' : '1fr', gap: 12 }}>
              <div style={{ display: 'grid', gap: 6, alignContent: 'start' }}>
                {meetingList.length === 0 ? (
                  <p className="office-muted">No peer consults or boardroom meetings recorded yet.</p>
                ) : (
                  meetingList.map((m) => (
                    <button
                      key={m.id}
                      type="button"
                      className="office-task-row"
                      style={{ textAlign: 'left', border: selectedMeeting === m.id ? '1px solid var(--primary)' : undefined }}
                      onClick={() => setSelectedMeeting(m.id)}
                    >
                      <span>
                        <strong>{m.title}</strong>
                        <small>{m.participants.join(' ↔ ')} · {m.status} · {fmtRelative(m.updated_at)}</small>
                      </span>
                    </button>
                  ))
                )}
              </div>

              {selectedMeeting && meetingDetail.data?.meeting ? (
                <div style={{ border: '1px solid var(--line)', borderRadius: 10, padding: 12, background: 'var(--surface)', display: 'grid', gap: 10 }}>
                  <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                    <strong>{meetingDetail.data.meeting.title}</strong>
                    <small>{meetingDetail.data.meeting.status}</small>
                  </div>
                  {meetingDetail.data.meeting.entries.map((entry) => (
                    <article key={entry.id} style={{ padding: '8px 10px', borderRadius: 8, background: entry.role === 'synthesis' ? 'var(--surface-2)' : 'transparent', border: '1px solid var(--line)' }}>
                      <div style={{ fontSize: 11, color: 'var(--text-3)', marginBottom: 4 }}>
                        <strong style={{ color: 'var(--text)' }}>{entry.speaker}</strong> · {entry.role}{entry.dissent ? ' · DISSENT' : ''} · {fmtRelative(entry.ts)}
                      </div>
                      <div style={{ whiteSpace: 'pre-wrap', fontSize: 13, lineHeight: 1.5 }}>{entry.text}</div>
                    </article>
                  ))}
                </div>
              ) : null}
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
