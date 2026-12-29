// Projects › one project. Everything about one registry row in one place: its
// tasks, its runs (with the log drawer), its Hindsight bank and its links.
//
// The registry row is what names the board, the bank and the runner, so this page
// works for any id the registry knows and degrades per card for an id it does not
// (unknown id: the service answers 404 `unknown project`, the header says so, and
// the task/run cards still query the id as a board/project name rather than
// blanking the page).
import React, { useEffect, useState } from 'react';
import { Link, useLocation, useParams, useSearchParams } from 'react-router-dom';
import { ChevronRight, CornerDownRight, RefreshCw } from 'lucide-react';
import { Badge, OpsHeader, PanelCard, Stat } from '../../ui';
import {
  LOG_REFRESH_MS,
  section,
  sectionStatus,
  useProjectDecisions,
  useTeamMemory,
  useTeamProject,
  useTeamProjects,
  useTeamReviews,
  useTeamRunLog,
  useTeamRuns,
  useTeamTasks,
  type MemoryBank,
  type TeamProject,
  type TeamReview,
  type TeamRun,
  type TeamTask,
  projectRow,
} from '../../team-api';
import { CopyButton, DegradedNote, EmptyNote, Sheet, fmtDuration, fmtInt, fmtRelative, statusLabel, statusTone } from '../team/common';
import { NewTaskSheet } from '../team/new-task';
import { logCommand, logLines } from '../team/runs';
import { ProjectLinkRow, parentName, repoHost, subprojectRefs } from './common';
import { DomainPanel, DomainTabs } from './domains';
import { tabsFor, unassigned, type DomainTab } from './attribution';
import { WorkBoard } from '../work/board';

const VERDICT_TONE: Record<string, 'emerald' | 'amber' | 'red' | 'slate'> = {
  approve: 'emerald',
  request_changes: 'amber',
  reject: 'red',
};

/** One line of the registry worth naming: a path, a remote, an account. */
function KeyValue({ label, value, mono = true }: { label: string; value: React.ReactNode; mono?: boolean }) {
  return (
    <div className="min-w-0">
      <div className="text-[11px] uppercase tracking-[0.08em] text-text-3">{label}</div>
      <div className={`mt-0.5 break-all text-sm text-text ${mono ? 'font-mono text-[12px]' : ''}`}>{value}</div>
    </div>
  );
}

function ReviewRow({ review }: { review: TeamReview }) {
  const href = review.href ?? `/projects/${encodeURIComponent(review.project ?? '')}/work/${encodeURIComponent(review.task_id ?? '')}`;
  return (
    <li className="rounded-[12px] border border-line-2 bg-surface px-4 py-3 shadow-sm">
      <div className="flex flex-wrap items-center gap-2">
        <Link to={href} className="min-w-0 flex-1 truncate font-mono text-[13px] text-text hover:underline">{review.task_id ?? '—'}</Link>
        {review.verdict ? <Badge label={statusLabel(review.verdict)} tone={VERDICT_TONE[review.verdict] ?? 'slate'} /> : null}
        {review.reviewer ? <Badge label={`reviewer ${review.reviewer}`} tone="violet" /> : null}
        {(review.blocking ?? 0) > 0 ? <Badge label={`${review.blocking} blocking`} tone="red" /> : null}
        {review.stale === true ? <Badge label="stale" tone="amber" /> : null}
      </div>
      <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-text-3">
        <span>major {fmtInt(review.major)}</span>
        <span>minor {fmtInt(review.minor)}</span>
        <span>nit {fmtInt(review.nit)}</span>
        {review.reviewed_commit ? <span className="font-mono">reviewed {review.reviewed_commit}</span> : null}
        {review.created_at ? <span>{fmtRelative(review.created_at)}</span> : null}
      </div>
      {review.stale === true && review.result_commit ? (
        <p className="mt-1 text-xs text-[#E79800]">This review is of commit {review.reviewed_commit ?? '?'}; the run produced {review.result_commit}.</p>
      ) : null}
      {review.summary ? <p className="mt-1 text-sm text-text-2">{review.summary}</p> : null}
    </li>
  );
}

export function Page() {
  const { id = '' } = useParams<{ id: string }>();
  const projectId = id.trim();
  const [searchParams, setSearchParams] = useSearchParams();
  const location = useLocation();

  const detail = useTeamProject(projectId || null);
  const listing = useTeamProjects();
  const env = detail.data;
  const data = env?.data ?? null;
  // Either shape the detail endpoint can answer with; `{"ok":false,…}` (unknown
  // project, registry unavailable) reads as "no row" rather than as a project.
  const row = projectRow(data);

  // The full listing, so a sub-project and a parent breadcrumb can be named from
  // the registry rather than from an id alone. Same query key as the index, so
  // this is usually a cache read.
  const listed = section<TeamProject[]>(listing.data?.data?.projects);
  const allRows = listed.ok ? listed.data ?? [] : [];
  const byId = new Map(allRows.map((p) => [p.id, p]));
  const board = (row?.board ?? projectId).trim();

  const tasks = useTeamTasks(board || null);
  const runs = useTeamRuns(projectId || null);
  const memory = useTeamMemory();
  const reviews = useTeamReviews({ project: projectId || null, limit: 20 });
  const decisions = useProjectDecisions(projectId || null);
  const decisionsData = decisions.data?.data ?? null;
  const decisionsOk = decisionsData?.ok === true;
  const decisionCounts = decisionsData?.counts ?? null;

  const [formOpen, setFormOpen] = useState(false);
  const [selected, setSelected] = useState<TeamRun | null>(null);
  const [auto, setAuto] = useState(true);

  const taskEnv = tasks.data;
  const taskData = taskEnv?.data ?? null;
  const boardOptions = taskData?.boards ?? [];
  const taskRows = (board ? taskData?.tasks ?? [] : []).filter((t) => !t.board || t.board === board);

  const runEnv = runs.data;
  const runData = runEnv?.data ?? null;
  const projectRuns = runData?.runs ?? [];

  const reviewEnv = reviews.data;
  const reviewData = reviewEnv?.data ?? null;
  const reviewItems = reviewData?.items ?? [];
  const reviewCoverage = reviewData?.coverage ?? null;
  const reviewBlocking = reviewItems.reduce((sum, r) => sum + (r.blocking ?? 0), 0);

  const log = useTeamRunLog(selected ? (selected.project ?? projectId) : null, selected?.task_id ?? null, auto ? LOG_REFRESH_MS : false);
  const logData = log.data?.data ?? null;
  const lines = logLines(logData?.lines, logData?.text);

  const bankId = (row?.bank ?? projectId).trim();
  const bankRows = section<MemoryBank[]>(memory.data?.data?.banks).data ?? [];
  const bank = bankRows.find((b) => b.bank_id === bankId) ?? null;

  const subprojects = row ? subprojectRefs(row, byId) : [];
  const parent = row ? parentName(row, byId) : null;
  const degradedSources = (row?.degraded_sources ?? []).filter((s): s is string => typeof s === 'string' && s.length > 0);
  const name = row?.name ?? projectId ?? 'Project';
  const host = repoHost(row?.repo?.remote);

  const domainParam = (searchParams.get('domain') ?? '').trim();
  const domains = row?.domains ?? [];
  const activeDomain = domainParam ? domains.find((d) => d.id === domainParam) ?? null : null;
  const tabs = tabsFor(row);
  const activeId = activeDomain?.id ?? 'overview';
  const unassignedTasks = unassigned(row?.tasks ?? []);
  const unassignedRuns = unassigned(row?.runs ?? []);

  useEffect(() => {
    if (activeId !== 'overview') return;
    const target = location.hash?.replace(/^#/, '');
    if (target) {
      requestAnimationFrame(() => {
        document.getElementById(target)?.scrollIntoView({ block: 'start' });
      });
    }
  }, [activeId, location.hash]);

  const selectTab = (tab: DomainTab) => {
    if (tab.kind === 'overview' || tab.kind === 'section') {
      setSearchParams({}, { replace: true });
      return;
    }
    if (tab.domainId) {
      setSearchParams({ domain: tab.domainId }, { replace: false });
    }
  };

  const failedRuns = projectRuns.filter((r) => ['failed', 'error'].includes((r.status ?? '').toLowerCase())).length;
  const needsHuman = projectRuns.filter((r) => r.needs_human === true).length;

  return (
    <>
      <nav aria-label="Breadcrumb" className="flex flex-wrap items-center gap-1 text-sm text-text-2">
        <Link to="/projects" className="font-medium text-primary hover:underline">Projects</Link>
        {parent ? (
          <>
            <ChevronRight size={14} className="text-text-3" />
            <Link to={`/projects/${row?.parent}`} className="font-medium text-primary hover:underline">{parent}</Link>
          </>
        ) : null}
        <ChevronRight size={14} className="text-text-3" />
        <span className="text-text">{name}</span>
      </nav>

      <DomainTabs
        project={row}
        projectId={projectId}
        tabs={tabs}
        activeId={activeId}
        onSelect={selectTab}
      />

      {activeDomain ? (
        <DomainPanel project={row!} domain={activeDomain} />
      ) : (
        <>
          {domainParam && domains.length > 0 ? (
            <p className="text-sm text-text-3">
              <span className="font-mono">{domainParam}</span> is not a domain of <span className="font-mono">{projectId}</span> — showing the Overview tab instead.
            </p>
          ) : null}

          <OpsHeader
            domain={row?.kind ? `Project · ${row.kind}` : 'Project'}
            title={name}
            description={row?.tagline ?? 'No registry row came back for this id — either the control plane could not be read or projects.yaml does not name it — so the fields in the header come from the route alone while the cards below still query that id as a board and a project name.'}
          >
            <Stat label="Status" value={statusLabel(row?.status)} />
            <Stat label="Board" value={board || '—'} />
            <Stat label="Open tasks" value={fmtInt(row?.open_tasks)} />
            <Stat label="Runs here" value={runs.isLoading ? '…' : fmtInt(projectRuns.length)} />
          </OpsHeader>

      <div id="work">
      <PanelCard
        eyebrow="Tasks · live"
        title="The project’s work"
        description="Ideas, upcoming tasks, current work, and completed results. Add a brief or follow up on an agent’s output."
        action={
          <button type="button" onClick={() => setFormOpen(true)} className="btn-primary inline-flex h-9 items-center gap-1 rounded-control px-4 text-sm font-medium">
            New task
          </button>
        }
      >
        <DegradedNote status={sectionStatus(section<{ tasks?: TeamTask[] | null }>(taskData), taskEnv)} what="Board rows" />
        {tasks.isLoading || runs.isLoading ? <p className="mb-3 text-sm text-text-2">Loading project work…</p> : null}
        <WorkBoard tasks={taskRows} runs={projectRuns} project={projectId} board={board} assignee={row?.profile ?? projectId} />
      </PanelCard>
      </div>

      <PanelCard
        eyebrow="Registry · live"
        title="Project details"
        description="The project’s repository, team, and shared memory."
        action={
          <div className="flex flex-wrap items-center gap-2">
            {row?.status ? <Badge label={statusLabel(row.status)} tone={statusTone(row.status)} /> : null}
            {row?.kind ? <Badge label={row.kind} tone="violet" /> : null}
            {row?.profile ? <Badge label={`profile ${row.profile}`} tone="slate" /> : null}
            {degradedSources.length > 0 ? <Badge label={`${degradedSources.length} rollup${degradedSources.length === 1 ? '' : 's'} degraded`} tone="amber" /> : null}
          </div>
        }
      >
        {detail.isLoading ? (
          <EmptyNote>Loading the registry row…</EmptyNote>
        ) : row ? (
          <div className="space-y-4">
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
              <KeyValue label="Board" value={row.board ?? '—'} />
              <KeyValue label="Bank" value={row.bank ?? '—'} />
              <KeyValue label="Profile" value={row.profile ?? '—'} />
              <KeyValue label="Runner" value={row.runner ?? 'no runner account'} />
              <KeyValue label="Repo remote" value={row.repo?.remote ?? 'no remote recorded'} />
              <KeyValue label="Default branch" value={row.repo?.default_branch ?? '—'} />
            </div>
            <div>
              <div className="text-[11px] uppercase tracking-[0.08em] text-text-3">Roots</div>
              {(row.roots ?? []).length === 0 ? (
                <p className="mt-1 text-sm text-text-3">No root paths in the registry yet{row.status === 'planned' ? ' — this project is still a gate, not a checkout' : ''}.</p>
              ) : (
                <ul className="mt-1 space-y-1.5">
                  {(row.roots ?? []).map((root) => (
                    <li key={root} className="flex items-center gap-2">
                      <span className="min-w-0 flex-1 break-all font-mono text-[12px] text-text-2">{root}</span>
                      <CopyButton value={root} label="Copy" title={`Copy ${root}`} />
                    </li>
                  ))}
                </ul>
              )}
            </div>
            {host ? (
              <p className="text-xs text-text-3">
                Forge: <span className="font-mono">{host}</span>
                {row.repo?.default_branch ? <> · default branch <span className="font-mono">{row.repo.default_branch}</span></> : null}
                {' '}— remotes are read from the registry, not probed.
              </p>
            ) : null}
            {degradedSources.length > 0 ? (
              <p className="text-xs text-text-3">
                <span className="font-medium text-[#E79800]">Degraded rollups:</span> {degradedSources.join(' · ')} — those fields read as a dash above.
                The registry row itself is intact; the cards further down state their own state.
              </p>
            ) : null}
          </div>
        ) : (
          <>
            <DegradedNote
              status={{ degraded: true, error: env?.error ?? (env?.status ? `the service answered HTTP ${env.status}` : 'no answer from the control plane') }}
              what="The registry row"
            />
            <p className="mt-3 text-sm text-text-3">
              No registry row for <span className="font-mono">{projectId || '(no id)'}</span>. The cards below still read
              that same name off the board and the run directories, so a project that exists on disk but is missing from
              projects.yaml renders as an unregistered project rather than as a blank page.
            </p>
          </>
        )}
      </PanelCard>

      {decisionsOk ? (
        <PanelCard
          eyebrow={decisionsData?.as_of ? `Decisions · as of ${decisionsData.as_of}` : 'Decisions'}
          title="Pending owner decisions"
          description="Flags and decisions from the project's decision register. Answers are recorded for the team — nothing here executes, flips a flag or clears a gate."
          action={<Link to={`/projects/${projectId}/decisions`} className="text-sm font-medium text-primary hover:underline">Open decisions</Link>}
        >
          <p className="text-sm text-text-2">{fmtInt(decisionCounts?.unanswered)} unanswered &middot; {fmtInt(decisionCounts?.blocking)} blocking</p>
        </PanelCard>
      ) : null}

      {subprojects.length > 0 ? (
        <PanelCard
          eyebrow="Sub-projects"
          title={`Work that hangs off ${name}`}
          description="A sub-project has its own board, bank and roots; it is listed here rather than as a card of its own on the projects index."
        >
          <div className="grid gap-3 sm:grid-cols-2">
            {subprojects.map((sub) => (
              <Link key={sub.id} to={`/projects/${sub.id}`} className="flex items-center gap-2 rounded-[12px] border border-line-2 bg-surface px-4 py-3 shadow-sm transition hover:border-primary">
                <CornerDownRight size={14} className="shrink-0 text-text-3" />
                <span className="min-w-0 flex-1 truncate text-sm font-medium text-text">{sub.name}</span>
                <span className="font-mono text-[11px] text-text-3">{sub.id}</span>
                <ChevronRight size={14} className="shrink-0 text-text-3" />
              </Link>
            ))}
          </div>
        </PanelCard>
      ) : null}

      {domains.length > 0 && (unassignedTasks.length > 0 || unassignedRuns.length > 0) ? (
        <PanelCard
          eyebrow="Unassigned"
          title="Work no rule could attribute"
          description="These rows carry no declared domain and no path or label rule fired. They are shown, never hidden and never guessed into a domain."
        >
          <div className="flex flex-wrap items-center gap-2">
            <Badge label={`${fmtInt(unassignedTasks.length)} work item${unassignedTasks.length === 1 ? '' : 's'}`} tone="amber" />
            <Badge label={`${fmtInt(unassignedRuns.length)} run${unassignedRuns.length === 1 ? '' : 's'}`} tone="amber" />
          </div>
          {unassignedTasks.length > 0 ? (
            <ul className="mt-4 space-y-2">
              {unassignedTasks.map((task) => (
                <li key={task.id} className="flex flex-wrap items-center gap-2 rounded-[12px] border border-line-2 bg-surface px-4 py-3 shadow-sm">
                  <span className="min-w-0 flex-1 truncate text-sm text-text">{task.title ?? '(untitled)'}</span>
                  <Badge label={statusLabel(task.status)} tone={statusTone(task.status)} />
                  <span className="font-mono text-[11px] text-text-3">{task.id}</span>
                </li>
              ))}
            </ul>
          ) : null}
        </PanelCard>
      ) : null}

      <details id="runs" className="border-t border-line-2 pt-4">
      <summary className="mb-4 cursor-pointer text-sm font-medium text-primary">Run history and technical logs ({projectRuns.length})</summary>
      <PanelCard
        eyebrow="Runs · live"
        title={projectId ? `Runs in ${projectId}` : 'Runs'}
        description="state.json and result.json per run, newest first. Tap a run to tail its log in a drawer; the tail is bounded server-side to 32 KB."
        action={
          <div className="flex flex-wrap items-center gap-2">
            <Badge label={runs.isLoading ? 'runs …' : `${fmtInt(projectRuns.length)} runs`} tone="slate" />
            {failedRuns > 0 ? <Badge label={`${fmtInt(failedRuns)} failed`} tone="red" /> : null}
            {needsHuman > 0 ? <Badge label={`${fmtInt(needsHuman)} needs a human`} tone="amber" /> : null}
            <button type="button" onClick={() => void runs.refetch()} className="inline-flex h-9 items-center gap-1 rounded-control border border-line bg-surface-2 px-3 text-sm font-medium text-text">
              <RefreshCw size={13} /> Refresh
            </button>
          </div>
        }
      >
        <DegradedNote status={sectionStatus(section<{ runs?: TeamRun[] | null }>(runData), runEnv)} what="Run list" />
        {runs.isLoading ? (
          <EmptyNote>Loading runs…</EmptyNote>
        ) : projectRuns.length === 0 ? (
          <EmptyNote>No runs recorded for {projectId || 'this project'}.</EmptyNote>
        ) : (
          <ul className="space-y-2">
            {projectRuns.map((r) => (
              <li key={`${r.project ?? projectId}/${r.task_id}`}>
                <button
                  type="button"
                  onClick={() => setSelected(r)}
                  className="flex w-full flex-wrap items-center gap-2 rounded-[12px] border border-line-2 bg-surface px-4 py-3 text-left text-sm shadow-sm transition hover:border-primary"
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
              </li>
            ))}
          </ul>
        )}
      </PanelCard>
      </details>

      <Sheet
        open={selected != null}
        title={selected ? `${selected.task_id} (${selected.project ?? projectId})` : 'Run log'}
        onClose={() => setSelected(null)}
        footer={
          selected ? (
            <div className="flex flex-wrap items-center justify-between gap-2">
              <label className="flex h-8 items-center gap-2 rounded-control border border-line bg-surface-2 px-3 text-xs font-medium text-text">
                <input type="checkbox" checked={auto} onChange={(e) => setAuto(e.target.checked)} />
                Auto-refresh 5 s
              </label>
              <div className="flex flex-wrap items-center gap-2">
                <button type="button" onClick={() => void log.refetch()} className="inline-flex h-8 items-center gap-1 rounded-control border border-line bg-surface-2 px-3 text-xs font-medium text-text">
                  <RefreshCw size={12} /> Now
                </button>
                <CopyButton label="Copy command" value={logCommand(selected.project ?? projectId, selected.task_id)} title="Copy a curl command that fetches the same tail" />
                <button type="button" onClick={() => setSelected(null)} className="h-8 rounded-control border border-line bg-surface-2 px-3 text-xs font-medium text-text">
                  Close
                </button>
              </div>
            </div>
          ) : undefined
        }
      >
        {selected ? (
          <>
            <div className="mb-2 flex flex-wrap items-center gap-2">
              <Badge label={logData?.stream ?? 'stdout'} tone="slate" />
              <Badge label={`tail ${logData?.tail ?? 200}`} tone="slate" />
              {logData?.bytes != null ? <Badge label={`${fmtInt(logData.bytes)} bytes`} tone="slate" /> : null}
              {logData?.truncated ? <Badge label="truncated" tone="amber" /> : null}
              {log.isFetching ? <span className="text-xs text-text-3">refreshing…</span> : null}
            </div>
            <DegradedNote status={log.data ? { degraded: log.data.degraded, error: log.data.error } : { degraded: false, error: null }} what="Run log" />
            {lines.length === 0 && !log.isLoading ? (
              <EmptyNote>The log is empty (or the run has not written to stdout yet).</EmptyNote>
            ) : (
              <pre className="max-h-[60vh] overflow-auto rounded-control bg-[#19213D] p-3 font-mono text-[11px] leading-5 text-[#E3E6EA]">
                {log.isLoading && lines.length === 0 ? '…' : lines.join('\n')}
              </pre>
            )}
            <p className="mt-2 text-xs text-text-3">
              The tail is bounded server-side; for the full log use the copied command and pipe it to a file.
            </p>
          </>
        ) : null}
      </Sheet>

      <PanelCard
        eyebrow="Review · live"
        title="What a second model said"
        description="Verdicts read from review.json, never softened. The coverage ratio is measured over real run directories — a missing review is a gap, not a pass."
        action={
          <div className="flex flex-wrap items-center gap-2">
            <Badge label={`${fmtInt(reviewItems.length)} verdict${reviewItems.length === 1 ? '' : 's'}`} tone="slate" />
            {reviewBlocking > 0 ? <Badge label={`${fmtInt(reviewBlocking)} blocking`} tone="red" /> : null}
            <Badge
              label={
                reviewCoverage?.ratio == null
                  ? 'coverage undefined'
                  : `coverage ${(reviewCoverage.ratio * 100).toFixed(0)}%`
              }
              tone="slate"
            />
          </div>
        }
      >
        <DegradedNote status={reviews.data ? { degraded: reviews.data.degraded, error: reviews.data.error } : { degraded: false, error: null }} what="Review list" />
        {reviews.isLoading ? (
          <EmptyNote>Loading reviews…</EmptyNote>
        ) : reviewItems.length === 0 ? (
          <EmptyNote>
            {reviewCoverage && (reviewCoverage.runs_missing_review ?? 0) > 0
              ? `No review.json for ${projectId}; ${fmtInt(reviewCoverage.runs_missing_review)} run${reviewCoverage.runs_missing_review === 1 ? '' : 's'} still need one.`
              : `No review.json reported for ${projectId}.`}
          </EmptyNote>
        ) : (
          <ul className="space-y-2">
            {reviewItems.map((r) => (
              <ReviewRow key={`${r.project}/${r.task_id}`} review={r} />
            ))}
          </ul>
        )}
      </PanelCard>

      <div id="memory">
      <PanelCard
        eyebrow="Memory · live"
        title={bankId ? `Hindsight bank: ${bankId}` : 'Hindsight bank'}
        description="The bank the registry names for this project. Facts are what the agents recall; documents are where those facts came from — and a memory with no reachable document is a claim, not evidence."
        action={<Link to="/memory" className="text-sm font-medium text-primary hover:underline">All banks</Link>}
      >
        <DegradedNote status={sectionStatus(section<MemoryBank[]>(memory.data?.data?.banks), memory.data)} what="Bank table" />
        {memory.isLoading ? (
          <EmptyNote>Loading banks…</EmptyNote>
        ) : !bank ? (
          <EmptyNote>
            No bank named <span className="font-mono">{bankId || '—'}</span> in the memory service
            {bankRows.length > 0 ? ` (it reports ${fmtInt(bankRows.length)} banks; see Memory)` : ''}.
          </EmptyNote>
        ) : (
          <div className="grid gap-3 sm:grid-cols-3">
            <Stat label="Facts" value={fmtInt(bank.fact_count)} />
            <Stat label="Documents" value={bank.document_count == null ? '—' : fmtInt(bank.document_count)} />
            <Stat label="Last document" value={bank.last_document_at ? fmtRelative(bank.last_document_at) : '—'} />
            {bank.last_document_at ? (
              <p className="text-xs text-text-3 sm:col-span-3">
                Last document read <span className="font-mono">{bank.last_document_at}</span>, bank id <span className="font-mono">{bank.bank_id}</span>.
              </p>
            ) : null}
          </div>
        )}
      </PanelCard>
      </div>

      <PanelCard
        eyebrow="Links"
        title="Where this project is worked on"
        description="The registry's own links. Paths are in-app surfaces; anything else opens in its own tab."
      >
        {(row?.links ?? []).length === 0 ? (
          <EmptyNote>No links recorded for this project in the registry.</EmptyNote>
        ) : (
          <div className="grid gap-3 sm:grid-cols-2">
            {(row?.links ?? []).map((l, i) => <ProjectLinkRow key={`${l.url ?? l.name ?? i}`} link={l} />)}
          </div>
        )}
      </PanelCard>

      <NewTaskSheet
        open={formOpen}
        onClose={() => setFormOpen(false)}
        boardOptions={boardOptions}
        defaultBoard={board}
      />
        </>
      )}
    </>
  );
}
