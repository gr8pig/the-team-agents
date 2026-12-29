// The work-item view: result and review first, with the original brief below.
// Policy, runner observations, and logs are available in technical details.
//
// `GET /work/{project}/{task_id}` answers a run-only `run_detail`
// (brief/state/postcheck/result/review slots) plus a `join: {status: disjoint}`
// note, because the kanban and run id spaces are disjoint. So this page states that no kanban card is attached
// and never invents one. Every string is a field from a file on disk or a
// literal from policies/policy.yaml — never a sentence composed about the run.
import React, { useMemo, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { ChevronRight, ExternalLink, FileText } from 'lucide-react';
import { Badge, OpsHeader, PanelCard, Stat } from '../../ui';
import {
  LOG_REFRESH_MS,
  projectRow,
  section,
  useTeamProject,
  useTeamRunLog,
  useTeamWorkItem,
  type WorkItemDetail,
} from '../../team-api';
import {
  CopyButton,
  DegradedNote,
  EmptyNote,
  Sheet,
  fmtDuration,
  fmtRelative,
  statusLabel,
  statusTone,
} from '../team/common';
import { logCommand, logLines } from '../team/runs';
import { OutputActions } from './output-actions';
import { RunUsagePanel } from './budget';
import type { RunBudget } from '../../team-api';
import {
  bandState,
  briefOf,
  consistencyFlags,
  durationPressure,
  flowSteps,
  missingReason,
  policyForRisk,
  postcheckOf,
  resultOf,
  reviewOf,
  severityGroups,
  stateOf,
  testJoin,
  type Pressure,
} from './bands';

const TONE: Record<Pressure, 'slate' | 'amber' | 'red'> = { ok: 'slate', near: 'amber', over: 'red', unknown: 'slate' };

const VERDICT_TONE: Record<string, 'emerald' | 'amber' | 'red' | 'slate'> = {
  approve: 'emerald',
  request_changes: 'amber',
  reject: 'red',
};

/** One band's own footer: the source file and where it lives on disk. */
function SourceLine({ file, runDir }: { file: string; runDir: string | null | undefined }) {
  return (
    <p className="mt-4 border-t border-line-2 pt-3 text-xs text-text-3">
      source: <span className="font-mono">{file}</span>
      {runDir ? (
        <>
          {' '}· <span className="font-mono break-all">{runDir}/{file}</span>
        </>
      ) : null}
    </p>
  );
}

/** A consistency contradiction, in the amber or red tone the kit already has. */
function FlagBanner({ tone, children }: { tone: 'amber' | 'red'; children: React.ReactNode }) {
  const cls = tone === 'red'
    ? 'rounded-control border border-[#FFE8EA] bg-[#FFE8EA]/50 p-4 text-sm'
    : 'rounded-control border border-[#FFF9E5] bg-[#FFF9E5]/50 p-4 text-sm';
  const text = tone === 'red' ? 'text-[#DE1F35]' : 'text-[#E79800]';
  return <div className={`${cls} mb-4`}><div className={`font-medium ${text}`}>{children}</div></div>;
}

function Mono({ children }: { children: React.ReactNode }) {
  return <span className="font-mono text-[12px] break-all">{children}</span>;
}

export function Page() {
  const { id = '', taskId = '' } = useParams<{ id: string; taskId: string }>();
  const projectId = id.trim();
  const task = taskId.trim();

  const work = useTeamWorkItem(projectId || null, task || null);
  const project = useTeamProject(projectId || null);
  const env = work.data;
  const detail = env?.data ?? null;
  const projectRowData = projectRow(project.data?.data);
  const projectName = projectRowData?.name ?? projectId;
  const board = projectRowData?.board ?? projectId;

  return (
    <WorkItemView
      projectId={projectId}
      taskId={task}
      projectName={projectName}
      board={board}
      detail={detail}
      loading={work.isLoading}
      status={env?.status ?? null}
      degraded={env?.degraded ?? false}
      error={env?.error ?? null}
    />
  );
}

function WorkItemView({
  projectId,
  taskId,
  projectName,
  board,
  detail,
  loading,
  status,
  degraded,
  error,
}: {
  projectId: string;
  taskId: string;
  projectName: string;
  board: string;
  detail: WorkItemDetail | null;
  loading: boolean;
  status: number | null;
  degraded: boolean;
  error: string | null;
}) {
  const [logOpen, setLogOpen] = useState(false);
  const [auto, setAuto] = useState(true);
  const log = useTeamRunLog(logOpen ? projectId || null : null, logOpen ? taskId || null : null, auto ? LOG_REFRESH_MS : false);
  const logData = log.data?.data ?? null;
  const lines = logLines(logData?.lines, logData?.text);

  const brief = briefOf(detail);
  const title = brief?.title ?? taskId;
  const notFound = status === 404 || (detail != null && detail.ok === false);
  const flags = useMemo(() => (detail ? consistencyFlags(detail) : null), [detail]);

  return (
    <>
      <nav aria-label="Breadcrumb" className="flex flex-wrap items-center gap-1 text-sm text-text-2">
        <Link to="/projects" className="font-medium text-primary hover:underline">Projects</Link>
        <ChevronRight size={14} className="text-text-3" />
        <Link to={`/projects/${projectId}`} className="font-medium text-primary hover:underline">{projectName}</Link>
        <ChevronRight size={14} className="text-text-3" />
        <Link to={`/projects/${projectId}#work`} className="font-medium text-primary hover:underline">Work</Link>
        <ChevronRight size={14} className="text-text-3" />
        <span className="font-mono text-[13px] text-text">{taskId}</span>
      </nav>

      <OpsHeader
        domain={projectName || 'Project'}
        title={title}
        description="Read the result, check the review, and decide what to do next. The original instructions and technical details are available below."
      >
        <Stat label="Status" value={statusLabel(stateOf(detail)?.state ?? resultOf(detail)?.status)} />
        <Stat label="Risk" value={<Badge label={brief?.risk ?? 'unknown'} tone={brief?.risk === 'high' ? 'red' : brief?.risk === 'medium' ? 'amber' : 'slate'} />} />
        <Stat label="Engine" value={stateOf(detail)?.engine ?? resultOf(detail)?.engine ?? '—'} />
        <Stat label="Duration" value={fmtDuration(resultOf(detail)?.duration_s)} />
      </OpsHeader>
      {detail && !loading ? <RunUsagePanel usage={resultOf(detail)?.usage} cost={resultOf(detail)?.cost} budget={resultOf(detail)?.budget ?? (detail.budget?.data as RunBudget | null)} /> : null}

      {loading ? (
        <PanelCard eyebrow="Work item" title="Loading…" description="Reading the run directory.">
          <EmptyNote>Loading the work item…</EmptyNote>
        </PanelCard>
      ) : notFound ? (
        <PanelCard eyebrow="Work item" title="Not found" description="The control plane answered that this run does not exist.">
          <p className="text-sm text-text-2">{error ?? `No work item for ${projectId}/${taskId}.`}</p>
        </PanelCard>
      ) : detail == null ? (
        <PanelCard eyebrow="Work item" title="Unavailable" description="The control plane could not answer for this run.">
          <DegradedNote status={{ degraded: true, error: error ?? 'no answer from the control plane' }} what="Work item" />
        </PanelCard>
      ) : (
        <WorkItemBands detail={detail} flags={flags} board={board} projectId={projectId} onOpenLog={() => setLogOpen(true)} />
      )}

      <Sheet
        open={logOpen}
        title={`${taskId} (${projectId}) · stdout`}
        onClose={() => setLogOpen(false)}
        footer={
          <div className="flex flex-wrap items-center justify-between gap-2">
            <label className="flex h-8 items-center gap-2 rounded-control border border-line bg-surface-2 px-3 text-xs font-medium text-text">
              <input type="checkbox" checked={auto} onChange={(e) => setAuto(e.target.checked)} />
              Auto-refresh 5 s
            </label>
            <CopyButton label="Copy command" value={logCommand(projectId, taskId)} title="Copy a curl command that fetches the same tail" />
          </div>
        }
      >
        <div className="mb-2 flex flex-wrap items-center gap-2">
          <Badge label={logData?.stream ?? 'stdout'} tone="slate" />
          <Badge label={`tail ${logData?.tail ?? 200}`} tone="slate" />
          {logData?.truncated ? <Badge label="truncated" tone="amber" /> : null}
        </div>
        <DegradedNote status={log.data ? { degraded: log.data.degraded, error: log.data.error } : { degraded: false, error: null }} what="Run log" />
        {lines.length === 0 && !log.isLoading ? (
          <EmptyNote>The log is empty (or the run has not written to stdout yet).</EmptyNote>
        ) : (
          <pre className="max-h-[60vh] overflow-auto rounded-control bg-[#19213D] p-3 font-mono text-[11px] leading-5 text-[#E3E6EA]">
            {log.isLoading && lines.length === 0 ? '…' : lines.join('\n')}
          </pre>
        )}
      </Sheet>
    </>
  );
}

function WorkItemBands({
  detail,
  flags,
  board,
  projectId,
  onOpenLog,
}: {
  detail: WorkItemDetail;
  flags: ReturnType<typeof consistencyFlags> | null;
  board: string;
  projectId: string;
  onOpenLog: () => void;
}) {
  const runDir = detail.run_dir;

  return (
    <div className="space-y-6">
      <OutputBand detail={detail} runDir={runDir} flags={flags} projectId={projectId} board={board} />
      <VerdictBand detail={detail} runDir={runDir} flags={flags} />
      <BriefBand detail={detail} runDir={runDir} />
      <details className="border-t border-line-2 pt-4">
        <summary className="cursor-pointer text-sm font-medium text-primary">How the work ran · policy, checks, and logs</summary>
        <div className="mt-4 space-y-4">
          <PlanBand detail={detail} runDir={runDir} />
          <ExecutionBand detail={detail} runDir={runDir} flags={flags} onOpenLog={onOpenLog} />
          {detail.join?.status === 'disjoint' ? <p className="text-xs text-text-2">This run has no linked task card. Planned tasks and runs are recorded separately.</p> : null}
        </div>
      </details>
    </div>
  );
}

function BriefBand({ detail, runDir }: { detail: WorkItemDetail; runDir: string | null | undefined }) {
  const slot = detail.brief;
  const state = bandState(slot);
  const brief = briefOf(detail);
  const scope = brief?.scope;
  const forbidden = scope?.forbidden_paths ?? [];
  const allowed = scope?.allowed_paths ?? [];
  const acceptance = brief?.acceptance ?? [];
  const commands = brief?.test_commands ?? [];
  const memory = brief?.memory;

  return (
    <PanelCard eyebrow="Instructions" title={brief?.title ?? 'Brief'} description="The brief the agent received and what done should look like.">
      {state === 'ok' && brief ? (
        <>
          <div className="space-y-4">
            {brief.objective ? <p className="whitespace-pre-line text-sm text-text-2">{brief.objective}</p> : null}
            {acceptance.length > 0 ? (
              <div>
                <div className="text-xs font-medium uppercase tracking-[0.08em] text-text-3">Acceptance</div>
                <ul className="mt-2 space-y-1">
                  {acceptance.map((item) => <li key={item} className="flex gap-2 text-sm text-text-2"><span>•</span><span>{item}</span></li>)}
                </ul>
              </div>
            ) : null}
            {commands.length > 0 ? (
              <div>
                <div className="text-xs font-medium uppercase tracking-[0.08em] text-text-3">Test commands</div>
                <ul className="mt-2 space-y-1.5">
                  {commands.map((cmd) => (
                    <li key={cmd} className="flex items-center gap-2">
                      <span className="min-w-0 flex-1"><Mono>{cmd}</Mono></span>
                      <CopyButton value={cmd} label="Copy" title={`Copy ${cmd}`} />
                    </li>
                  ))}
                </ul>
              </div>
            ) : null}
            {allowed.length > 0 || forbidden.length > 0 ? (
              <div className="grid gap-3 sm:grid-cols-2">
                {allowed.length > 0 ? (
                  <div>
                    <div className="text-xs font-medium uppercase tracking-[0.08em] text-text-3">Allowed paths</div>
                    <ul className="mt-1 space-y-0.5">{allowed.map((p) => <li key={p} className="text-xs text-text-2"><Mono>{p}</Mono></li>)}</ul>
                  </div>
                ) : null}
                {forbidden.length > 0 ? (
                  <div>
                    <div className="text-xs font-medium uppercase tracking-[0.08em] text-text-3">Forbidden paths</div>
                    <ul className="mt-1 space-y-0.5">{forbidden.map((p) => <li key={p} className="text-xs text-[#DE1F35]"><Mono>{p}</Mono></li>)}</ul>
                  </div>
                ) : null}
              </div>
            ) : null}
            <div className="flex flex-wrap items-center gap-2">
              {brief.risk ? <Badge label={brief.risk} tone={brief.risk === 'high' ? 'red' : brief.risk === 'medium' ? 'amber' : 'slate'} /> : null}
              {brief.worker ? <Badge label={`worker ${brief.worker}`} tone="slate" /> : null}
              {brief.engine ? <Badge label={`engine ${brief.engine}`} tone="slate" /> : null}
              {brief.reviewer ? <Badge label={`reviewer ${brief.reviewer}`} tone="violet" /> : null}
            </div>
            {memory ? (
              <p className="text-xs text-text-3">
                {memory.recall === false ? 'no recall' : `recalled from bank ${memory.bank_id ?? '—'}`}
                {memory.retain_mode === 'curated_task_summary' ? '; retained a curated summary' : memory.retain_mode === 'none' ? '; retained nothing' : ''}
              </p>
            ) : null}
          </div>
        </>
      ) : (
        <DegradedNote status={{ degraded: true, error: missingReason(slot, 'task.json') }} what="Brief" />
      )}
      <SourceLine file="task.json" runDir={runDir} />
    </PanelCard>
  );
}

function PlanBand({ detail, runDir }: { detail: WorkItemDetail; runDir: string | null | undefined }) {
  const brief = briefOf(detail);
  const policy = policyForRisk(brief?.risk);
  const steps = policy ? flowSteps(policy.flow, detail) : [];

  return (
    <PanelCard eyebrow="PLAN" title="What is supposed to happen next" description="The required checks and human decisions for this work.">
      {policy == null ? (
        <EmptyNote>
          The brief carries no risk class (or none of low/medium/high), so no policy flow can be selected. No flow is shown rather than guessing one.
        </EmptyNote>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-1.5">
            {steps.map((step, i) => (
              <React.Fragment key={`${step.name}-${i}`}>
                {i > 0 ? <ChevronRight size={14} className="shrink-0 text-text-3" /> : null}
                <Badge
                  label={step.humanRequired ? `Needs you · ${statusLabel(step.name)}` : step.state === 'not reached' ? statusLabel(step.name) : `${step.state} · ${statusLabel(step.name)}`}
                  tone={step.humanRequired ? 'amber' : step.state === 'done' ? 'emerald' : step.state === 'failed' ? 'red' : 'slate'}
                />
              </React.Fragment>
            ))}
          </div>
          <p className="mt-3 text-xs text-text-3">
            Steps this surface has no artefact for read <span className="font-mono">not reached</span>; a step the flow names as a human action reads <span className="font-mono">needs a human</span>.
          </p>
          <div className="mt-4 flex flex-wrap items-center gap-2">
            <Badge label={`human_required: ${policy.human_required}`} tone={policy.human_required ? 'amber' : 'slate'} />
            <Badge label={`second_model_required: ${policy.second_model_required}`} tone="slate" />
            <Badge label={`security_review_required: ${policy.security_review_required}`} tone={policy.security_review_required ? 'amber' : 'slate'} />
            <Badge label={`concurrency_limit: ${policy.concurrency_limit ?? '—'}`} tone="slate" />
          </div>
        </>
      )}
      <SourceLine file="policies/policy.yaml" runDir={null} />
    </PanelCard>
  );
}

function ExecutionBand({
  detail,
  runDir,
  flags,
  onOpenLog,
}: {
  detail: WorkItemDetail;
  runDir: string | null | undefined;
  flags: ReturnType<typeof consistencyFlags> | null;
  onOpenLog: () => void;
}) {
  const stateSlot = detail.state;
  const state = stateOf(detail);
  const postcheck = postcheckOf(detail);
  const result = resultOf(detail);
  const maxRuntime = briefOf(detail)?.max_runtime_minutes ?? null;
  const pressure = durationPressure(result?.duration_s ?? null, maxRuntime);
  const exitCode = state?.exit_code;

  return (
    <PanelCard eyebrow="EXECUTION" title="What actually ran" description="state.json and postcheck.json — the runner's own observations, not the engine's claim.">
      {flags?.result_success_but_nothing_committed ? (
        <FlagBanner tone="red">The engine reported success; the runner found no commit.</FlagBanner>
      ) : null}
      {bandState(stateSlot) === 'ok' ? (
        <>
          <div className="flex flex-wrap items-center gap-2">
            {state?.state ? <Badge label={statusLabel(state.state)} tone={statusTone(state.state)} /> : null}
            {state?.engine ? <Badge label={state.engine} tone="slate" /> : null}
            <Badge label={maxRuntime != null ? `duration ${fmtDuration(result?.duration_s)} / ${maxRuntime} min` : `duration ${fmtDuration(result?.duration_s)}`} tone={TONE[pressure]} />
            {typeof exitCode === 'number' && exitCode !== 0 ? <Badge label={`exit ${exitCode}`} tone="red" /> : null}
          </div>
          <div className="mt-4 space-y-2 text-sm text-text-2">
            {state?.started_at || state?.finished_at ? (
              <p className="text-xs text-text-3">
                {fmtRelative(state?.started_at)} · finished {fmtRelative(state?.finished_at)}
              </p>
            ) : null}
            {result?.branch || result?.worktree ? (
              <div className="flex flex-wrap items-center gap-2">
                <Mono>{result.branch ?? result.worktree}</Mono>
                <CopyButton value={result.branch ?? result.worktree ?? ''} label="Copy" />
              </div>
            ) : null}
            {postcheck?.base_sha || postcheck?.head_sha ? (
              <p className="text-xs"><span className="text-text-3">base</span> <Mono>{postcheck.base_sha ?? '—'}</Mono> <span className="text-text-3">→ head</span> <Mono>{postcheck.head_sha ?? '—'}</Mono></p>
            ) : null}
            <p className="text-sm">
              {postcheck?.committed_by_agent_job === true ? 'the runner verified a commit exists' : postcheck?.committed_by_agent_job === false ? 'nothing was committed' : 'commit status not recorded'}
            </p>
            {postcheck?.porcelain_clean === false ? (
              <p className="text-sm">the worktree was dirty at exit</p>
            ) : postcheck?.porcelain_clean === true ? (
              <p className="text-sm">the worktree was clean at exit</p>
            ) : null}
          </div>
          <button
            type="button"
            onClick={onOpenLog}
            className="mt-4 inline-flex h-9 items-center gap-1.5 rounded-control border border-line bg-surface-2 px-3 text-sm font-medium text-text"
          >
            <FileText size={14} /> View log tail
          </button>
        </>
      ) : (
        <DegradedNote status={{ degraded: true, error: missingReason(stateSlot, 'state.json') }} what="Execution" />
      )}
      <SourceLine file="state.json" runDir={runDir} />
    </PanelCard>
  );
}

function OutputBand({ detail, runDir, flags, projectId, board }: { detail: WorkItemDetail; runDir: string | null | undefined; flags: ReturnType<typeof consistencyFlags> | null; projectId: string; board: string }) {
  const slot = detail.result;
  const state = bandState(slot);
  const result = resultOf(detail);
  const brief = briefOf(detail);
  const tests = testJoin(brief?.test_commands ?? [], result?.tests ?? []);
  const files = result?.files_changed ?? [];
  const warnings = result?.warnings ?? [];

  return (
    <PanelCard eyebrow="Result" title="What the agent produced" description="The agent’s summary, changes, and checks.">
      {flags?.result_success_but_nothing_committed ? <FlagBanner tone="red">The agent reported success, but the runner found no commit. Review the work before acting on this result.</FlagBanner> : null}
      {flags?.tests_demanded_not_run.length ? (
        <FlagBanner tone="red">
          These demanded commands never ran: {flags.tests_demanded_not_run.map((c) => `"${c}"`).join(', ')}.
        </FlagBanner>
      ) : null}
      {flags?.needs_human_without_reason ? (
        <FlagBanner tone="amber">Flagged for a human with no warning recorded.</FlagBanner>
      ) : null}
      {state === 'ok' && result ? (
        <div className="space-y-4">
          {result.summary ? <p className="whitespace-pre-line text-sm leading-6 text-text-2">{result.summary}</p> : <p className="text-sm text-text-2">The agent did not record a result summary.</p>}
          <OutputActions title={brief?.title ?? detail.task_id ?? "Agent result"} text={result.summary ?? "No summary recorded."} source={`${detail.project}/${detail.task_id}`} project={projectId} board={board} />
          <div className="flex flex-wrap items-center gap-2">
            {result.status ? <Badge label={statusLabel(result.status)} tone={statusTone(result.status)} /> : null}
            {result.needs_human === true ? <Badge label="needs a human" tone="amber" /> : null}
          </div>
          {result.needs_human === true && warnings.length > 0 ? (
            <p className="text-xs text-text-3">why: {warnings.join(' · ')}</p>
          ) : null}
          {result.commit || result.branch ? (
            <div className="flex flex-wrap items-center gap-2">
              <span className="text-xs text-text-3">commit <Mono>{result.commit ?? '—'}</Mono></span>
              <CopyButton value={result.commit ?? result.branch ?? ''} label="Copy" />
            </div>
          ) : null}
          {files.length > 0 ? (
            <div>
              <div className="text-xs font-medium uppercase tracking-[0.08em] text-text-3">Files changed</div>
              <ul className="mt-1 space-y-0.5">{files.map((p) => <li key={p} className="text-xs text-text-2"><Mono>{p}</Mono></li>)}</ul>
            </div>
          ) : null}
          {tests.length > 0 ? (
            <div>
              <div className="text-xs font-medium uppercase tracking-[0.08em] text-text-3">Tests</div>
              <ul className="mt-1 space-y-1">
                {tests.map((row) => (
                  <li key={`${row.command}-${row.state}`} className="flex flex-wrap items-center gap-2 text-xs">
                    <Badge label={row.state} tone={row.state === 'passed' ? 'emerald' : row.state === 'failed' ? 'red' : row.state === 'not run' ? 'amber' : 'slate'} />
                    <Mono>{row.command}</Mono>
                  </li>
                ))}
              </ul>
            </div>
          ) : null}
          {warnings.length > 0 ? (
            <div>
              <div className="text-xs font-medium uppercase tracking-[0.08em] text-text-3">Warnings</div>
              <ul className="mt-1 space-y-0.5">{warnings.map((w) => <li key={w} className="text-xs text-text-2">{w}</li>)}</ul>
            </div>
          ) : null}
          {result.pr_url ? (
            <a href={result.pr_url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 text-sm font-medium text-primary hover:underline">
              Pull request <ExternalLink size={13} />
            </a>
          ) : null}
          <p className="text-xs text-text-3">
            {result.memory_retained === true ? 'a curated summary was written to the bank' : result.memory_retained === false ? 'nothing was retained' : ''}
          </p>
        </div>
      ) : (
        <DegradedNote status={{ degraded: true, error: missingReason(slot, 'result.json') }} what="Output" />
      )}
      <SourceLine file="result.json" runDir={runDir} />
    </PanelCard>
  );
}

function VerdictBand({ detail, runDir, flags }: { detail: WorkItemDetail; runDir: string | null | undefined; flags: ReturnType<typeof consistencyFlags> | null }) {
  const slot = detail.review;
  const state = bandState(slot);
  const review = reviewOf(detail);
  const result = resultOf(detail);
  const groups = severityGroups(review?.findings ?? []);
  const blocking = groups.blocking.length;
  const stale = review?.reviewed_commit && result?.commit && review.reviewed_commit !== result.commit;
  const risk = briefOf(detail)?.risk ?? null;
  const reviewRequired = risk === 'medium' || risk === 'high';

  return (
    <PanelCard eyebrow="Review" title="Independent review" description="Check the reviewer’s findings before acting on the result.">
      {flags?.review_stale || stale ? (
        <FlagBanner tone="amber">This review is of commit {review?.reviewed_commit ?? '?'}; the run produced {result?.commit ?? '?'}.</FlagBanner>
      ) : null}
      {state === 'ok' && review ? (
        <div className="space-y-4">
          <div className="flex flex-wrap items-center gap-2">
            {review.verdict ? <Badge label={statusLabel(review.verdict)} tone={VERDICT_TONE[review.verdict] ?? 'slate'} /> : null}
            {review.reviewer ? <Badge label={`reviewer ${review.reviewer}`} tone="violet" /> : null}
            {blocking > 0 ? <Badge label={`${blocking} blocking`} tone="red" /> : null}
          </div>
          {review.reviewed_commit ? (
            <p className="text-xs text-text-3">reviewed commit <Mono>{review.reviewed_commit}</Mono></p>
          ) : null}
          {review.summary ? <p className="whitespace-pre-line text-sm text-text-2">{review.summary}</p> : null}
          {(['blocking', 'major', 'minor', 'nit'] as const).map((severity) =>
            groups[severity].length === 0 ? null : (
              <details key={severity} open={severity === 'blocking'}>
                <summary className="cursor-pointer text-sm font-medium text-text">{severity} ({groups[severity].length})</summary>
                <ul className="mt-2 space-y-2">
                  {groups[severity].map((f, i) => (
                    <li key={`${severity}-${i}`} className="rounded-control border border-line-2 bg-surface-2 p-3">
                      <div className="text-xs text-text-3"><Mono>{f.file}{f.line != null ? `:${f.line}` : ''}</Mono></div>
                      <div className="mt-1 text-sm font-medium text-text">{f.title}</div>
                      <div className="mt-1 text-sm text-text-2">{f.detail}</div>
                    </li>
                  ))}
                </ul>
              </details>
            ),
          )}
          {review.findings?.length === 0 ? <EmptyNote>No findings.</EmptyNote> : null}
        </div>
      ) : (
        reviewRequired ? (
          <div className="rounded-control border border-[#FFF9E5] bg-[#FFF9E5]/50 p-4 text-sm">
            <div className="font-medium text-[#E79800]">review required · not found</div>
            <div className="mt-1 text-text-2">
              {risk === 'high' ? 'High' : 'Medium'}-risk work requires a second model, and no review.json is present
              {runDir ? <> at <Mono>{runDir}/review.json</Mono></> : <> at review.json</>}.
              {state === 'unparsable' && slot?.error ? <> The file could not be read: {slot.error}</> : null}
            </div>
          </div>
        ) : (
          <p className="text-sm text-text-3">
            {risk === 'low' ? 'A second review is optional for low-risk work. No review is recorded.' : 'The risk class is unknown, so the review requirement cannot be determined. No review is recorded.'}
          </p>
        )
      )}
      <SourceLine file="review.json" runDir={runDir} />
    </PanelCard>
  );
}
