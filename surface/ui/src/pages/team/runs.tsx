// Team › Runs — what the runners are doing, and what happened to the last one.
//
// The list is `/api/team/runs` (state.json + result.json under
// /srv/ai-runners/<project>/runs/). Selecting a run tails
// `/api/team/runs/{project}/{task_id}/log`, bounded server-side to 32 KB, with
// a 5 s auto-refresh toggle for a job that is still writing.
import React, { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { ChevronRight, RefreshCw } from 'lucide-react';
import { Badge, OpsHeader, PanelCard, Stat } from '../../ui';
import { LOG_REFRESH_MS, section, sectionStatus, useTeamRunLog, useTeamRuns, type TeamRun } from '../../team-api';
import { CopyButton, DegradedNote, EmptyNote, fmtDuration, fmtInt, fmtRelative, statusLabel, statusTone } from './common';

const STREAM = 'stdout';
const TAIL = 200;

const VERDICT_TONE: Record<string, 'emerald' | 'amber' | 'red' | 'slate'> = {
  approve: 'emerald',
  request_changes: 'amber',
  reject: 'red',
};

/** The command a founder would run to see the same bytes without this page.
 *  Exported because one project's page tails the same log in its own drawer. */
export function logCommand(project: string, taskId: string): string {
  const origin = typeof window === 'undefined' ? 'https://team.example.com' : window.location.origin;
  return `curl -sS -u "$TEAM_UI_USER" '${origin}/api/team/runs/${encodeURIComponent(project)}/${encodeURIComponent(taskId)}/log?stream=${STREAM}&tail=${TAIL}'`;
}

export const logLines = (lines?: string[] | null, text?: string | null): string[] => {
  if (lines && lines.length > 0) return lines;
  if (typeof text === 'string' && text.length > 0) return text.replace(/\n$/, '').split('\n');
  return [];
};

export function Page() {
  const [project, setProject] = useState<string | null>(null);
  const [selected, setSelected] = useState<{ project: string; task_id: string } | null>(null);
  const [auto, setAuto] = useState(true);
  const [statusFilter, setStatusFilter] = useState('all');

  const runs = useTeamRuns(project);
  const env = runs.data;
  const data = env?.data ?? null;
  // `/runs` lists rows, not project names, so the picker is built from the
  // unfiltered feed (a `projects` list is used when the service sends one).
  const everything = useTeamRuns(null).data?.data;
  const listed = everything?.projects
    ?? [...new Set((everything?.runs ?? []).map((r) => r.project).filter((name): name is string => Boolean(name)))].sort();

  useEffect(() => {
    if (project == null && listed.length > 0) setProject(listed[0]);
  }, [project, listed]);

  const rows = project ? data?.runs ?? [] : [];
  const statuses = useMemo(() => [...new Set(rows.map((r) => (r.status ?? 'unknown').toLowerCase()))].sort(), [rows]);
  const shown = statusFilter === 'all' ? rows : rows.filter((r) => (r.status ?? 'unknown').toLowerCase() === statusFilter);

  const log = useTeamRunLog(selected?.project ?? null, selected?.task_id ?? null, auto ? LOG_REFRESH_MS : false);
  const logEnv = log.data;
  const logData = logEnv?.data ?? null;
  const lines = logLines(logData?.lines, logData?.text);
  const failed = rows.filter((r) => ['failed', 'error'].includes((r.status ?? '').toLowerCase())).length;
  const needsHuman = rows.filter((r) => r.needs_human === true).length;

  return (
    <>
      <OpsHeader
        domain="Team"
        title="Runner queue and run logs."
        description="Each run is one task executed by agent-job under the project's runner account, with Claude Code or Codex as the engine. The task contract decides when it is done; a run that needs a human says so."
      >
        <Stat label="Project" value={project ?? '—'} />
        <Stat label="Runs" value={runs.isLoading ? '…' : fmtInt(rows.length)} />
        <Stat label="Failed" value={fmtInt(failed)} />
        <Stat label="Needs a human" value={fmtInt(needsHuman)} />
      </OpsHeader>

      <PanelCard
        eyebrow="Runs · live"
        title={project ? `Runs in ${project}` : 'Choose a project'}
        description="state.json and result.json per run, newest first. Tap a run to tail its log below."
        action={
          <div className="flex flex-wrap items-center gap-2">
            <select
              value={project ?? ''}
              onChange={(e) => {
                setProject(e.target.value || null);
                setSelected(null);
              }}
              aria-label="Project"
              className="h-9 rounded-control border border-line bg-surface-2 px-3 text-sm text-text outline-none focus:border-primary"
            >
              {listed.length === 0 ? <option value="">no projects reported</option> : null}
              {listed.map((p) => <option key={p} value={p}>{p}</option>)}
            </select>
            <select
              value={statusFilter}
              onChange={(e) => setStatusFilter(e.target.value)}
              aria-label="Status filter"
              className="h-9 rounded-control border border-line bg-surface-2 px-3 text-sm text-text outline-none focus:border-primary"
            >
              <option value="all">all statuses</option>
              {statuses.map((s) => <option key={s} value={s}>{statusLabel(s)}</option>)}
            </select>
            <button type="button" onClick={() => void runs.refetch()} className="inline-flex h-9 items-center gap-1 rounded-control border border-line bg-surface-2 px-3 text-sm font-medium text-text">
              <RefreshCw size={13} /> Refresh
            </button>
          </div>
        }
      >
        <DegradedNote status={sectionStatus(section<{ runs?: TeamRun[] | null }>(data), env)} what="Run list" />
        {runs.isLoading ? (
          <EmptyNote>Loading runs…</EmptyNote>
        ) : shown.length === 0 ? (
          <EmptyNote>{project ? `No runs${statusFilter === 'all' ? '' : ` with status ${statusFilter}`} in ${project}.` : 'No projects reported by the control plane.'}</EmptyNote>
        ) : (
          <ul className="space-y-2">
            {shown.map((r) => {
              const key = `${r.project ?? project}/${r.task_id}`;
              const isSelected = selected?.task_id === r.task_id && selected?.project === (r.project ?? project);
              const href = `/projects/${encodeURIComponent(r.project ?? project ?? '')}/work/${encodeURIComponent(r.task_id)}`;
              return (
                <li key={key}>
                  <div className="flex items-stretch gap-2">
                    <button
                      type="button"
                      onClick={() => setSelected({ project: r.project ?? project ?? '', task_id: r.task_id })}
                      className={`flex min-w-0 flex-1 flex-wrap items-center gap-2 rounded-[12px] border px-4 py-3 text-left text-sm transition ${isSelected ? 'border-primary bg-surface-2' : 'border-line-2 bg-surface shadow-sm hover:border-primary'}`}
                    >
                      <span className="min-w-0 flex-1 truncate font-mono text-[13px] text-text">{r.task_id}</span>
                      <Badge label={statusLabel(r.status)} tone={statusTone(r.status)} />
                      {r.engine ? <Badge label={r.engine} tone="slate" /> : null}
                      {r.review_verdict ? <Badge label={statusLabel(r.review_verdict)} tone={VERDICT_TONE[r.review_verdict] ?? 'slate'} /> : null}
                      {(r.review_blocking_count ?? 0) > 0 ? <Badge label={`${r.review_blocking_count} blocking`} tone="red" /> : null}
                      {r.needs_human === true ? <Badge label="needs a human" tone="amber" /> : null}
                      {typeof r.exit_code === 'number' && r.exit_code !== 0 ? <Badge label={`exit ${r.exit_code}`} tone="red" /> : null}
                      <span className="text-xs text-text-3">{fmtDuration(r.duration_s)}</span>
                      <span className="text-xs text-text-3">{fmtRelative(r.finished_at ?? r.started_at)}</span>
                    </button>
                    <Link
                      to={href}
                      className="inline-flex shrink-0 items-center gap-1 rounded-[12px] border border-line-2 bg-surface px-3 text-xs font-medium text-text shadow-sm transition hover:border-primary"
                      title="Open the work item"
                    >
                      Work item <ChevronRight size={13} className="text-text-3" />
                    </Link>
                  </div>
                </li>
              );
            })}
          </ul>
        )}
      </PanelCard>

      <PanelCard
        eyebrow="Run log · live"
        title={selected ? `${selected.task_id} (${selected.project})` : 'Select a run'}
        description="The tail the service bounded to 32 KB. Auto-refresh polls every 5 s while a run is still writing; the command copies out to a terminal for anything longer."
        action={
          selected ? (
            <div className="flex flex-wrap items-center gap-2">
              <label className="flex h-8 items-center gap-2 rounded-control border border-line bg-surface-2 px-3 text-xs font-medium text-text">
                <input type="checkbox" checked={auto} onChange={(e) => setAuto(e.target.checked)} />
                Auto-refresh 5 s
              </label>
              <button type="button" onClick={() => void log.refetch()} className="inline-flex h-8 items-center gap-1 rounded-control border border-line bg-surface-2 px-3 text-xs font-medium text-text">
                <RefreshCw size={12} /> Now
              </button>
              <CopyButton label="Copy command" value={logCommand(selected.project, selected.task_id)} title="Copy a curl command that fetches the same tail" />
              <button type="button" onClick={() => setSelected(null)} className="h-8 rounded-control border border-line bg-surface-2 px-3 text-xs font-medium text-text">
                Close
              </button>
            </div>
          ) : undefined
        }
      >
        {!selected ? (
          <EmptyNote>Pick a run above to tail its {STREAM}.</EmptyNote>
        ) : (
          <>
            <div className="mb-2 flex flex-wrap items-center gap-2">
              <Badge label={logData?.stream ?? STREAM} tone="slate" />
              <Badge label={`tail ${logData?.tail ?? TAIL}`} tone="slate" />
              {logData?.bytes != null ? <Badge label={`${fmtInt(logData.bytes)} bytes`} tone="slate" /> : null}
              {logData?.truncated ? <Badge label="truncated" tone="amber" /> : null}
              {log.isFetching ? <span className="text-xs text-text-3">refreshing…</span> : null}
            </div>
            <DegradedNote status={log.data ? { degraded: log.data.degraded, error: log.data.error } : { degraded: false, error: null }} what="Run log" />
            {lines.length === 0 && !log.isLoading ? (
              <EmptyNote>The log is empty (or the run has not written to {STREAM} yet).</EmptyNote>
            ) : (
              <pre className="max-h-[60vh] overflow-auto rounded-control bg-[#19213D] p-3 font-mono text-[11px] leading-5 text-[#E3E6EA]">
                {log.isLoading && lines.length === 0 ? '…' : lines.join('\n')}
              </pre>
            )}
            <p className="mt-2 text-xs text-text-3">
              The tail is bounded server-side; for the full log use the copied command and pipe it to a file. Each run also writes <span className="font-mono">state.json</span> and, when it finishes, <span className="font-mono">result.json</span> next to the log.
            </p>
          </>
        )}
      </PanelCard>
    </>
  );
}
