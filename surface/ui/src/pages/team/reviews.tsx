// Team › Reviews — the second-model review surface and the measured compliance number.
//
// One row per run that has a review.json (never graded or softened), plus the coverage
// object that counts, over real run directories, how many runs required a second model
// and how many actually have one. `?missing=1` emphasises the gap instead of the list:
// a missing review is counted, not listed, because there is no review.json to show.
import { useMemo } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { ChevronRight, RefreshCw } from 'lucide-react';
import { Badge, OpsHeader, PanelCard, Stat } from '../../ui';
import { useTeamReviews, type TeamReview } from '../../team-api';
import { DegradedNote, EmptyNote, fmtInt, fmtRelative, statusLabel } from './common';
import { PROJECTS } from '../../registry.generated';

const VERDICT_TONE: Record<string, 'emerald' | 'amber' | 'red' | 'slate'> = {
  approve: 'emerald',
  request_changes: 'amber',
  reject: 'red',
};

function ratioLabel(ratio?: number | null): string {
  if (typeof ratio !== 'number' || !Number.isFinite(ratio)) return 'undefined (0 required)';
  return `${(ratio * 100).toFixed(0)}%`;
}

export function Page() {
  const [searchParams, setSearchParams] = useSearchParams();
  const missingOnly = searchParams.get('missing') === '1';
  const project = searchParams.get('project') ?? '';
  const verdict = searchParams.get('verdict') ?? '';
  const severity = searchParams.get('severity') ?? '';

  const reviews = useTeamReviews({
    project: project || null,
    verdict: verdict || null,
    severity: severity || null,
    limit: 200,
  });
  const env = reviews.data;
  const data = env?.data ?? null;
  const items = data?.items ?? [];
  const coverage = data?.coverage ?? null;
  const blocking = items.reduce((sum, r) => sum + (r.blocking ?? 0), 0);

  const setParam = (key: string, value: string) => {
    const next = new URLSearchParams(searchParams);
    if (value) next.set(key, value);
    else next.delete(key);
    setSearchParams(next, { replace: true });
  };

  const verdicts = useMemo(() => ['approve', 'request_changes', 'reject'], []);
  const severities = useMemo(() => ['blocking', 'major', 'minor', 'nit'], []);

  return (
    <>
      <nav aria-label="Breadcrumb" className="flex flex-wrap items-center gap-1 text-sm text-text-2">
        <Link to="/" className="font-medium text-primary hover:underline">Team</Link>
        <ChevronRight size={14} className="text-text-3" />
        <span className="text-text">Reviews</span>
      </nav>

      <OpsHeader
        domain="Team"
        title="Second-model review, measured not assumed."
        description="One row per run that produced a review.json, read verbatim and never graded again. The coverage number counts, over real run directories, how many runs required a second model and how many actually have one."
      >
        <Stat label="Reviews" value={reviews.isLoading ? '…' : fmtInt(data?.total)} />
        <Stat label="Blocking findings" value={fmtInt(blocking)} />
        <Stat label="Coverage" value={ratioLabel(coverage?.ratio)} />
        <Stat label="Missing" value={coverage?.runs_missing_review == null ? '—' : fmtInt(coverage.runs_missing_review)} />
      </OpsHeader>

      {missingOnly ? (
        <div className="rounded-control border border-[#FFF9E5] bg-[#FFF9E5]/50 p-4 text-sm">
          <div className="font-medium text-[#E79800]">Reviews missing</div>
          <div className="mt-1 text-text-2">
            {coverage?.runs_missing_review == null
              ? 'The measured gap is not available from the control plane.'
              : `${fmtInt(coverage.runs_missing_review)} run${coverage.runs_missing_review === 1 ? '' : 's'} required a second model and has no review.json. A missing review is counted, not listed — there is no verdict to show.`}{' '}
            {coverage?.risk_unknown ? `${fmtInt(coverage.risk_unknown)} run${coverage.risk_unknown === 1 ? '' : 's'} have no readable risk and are excluded from the ratio.` : ''}
          </div>
        </div>
      ) : null}

      <PanelCard
        eyebrow="Coverage · measured"
        title="How often review actually ran"
        description="Counted over real run directories in the last 30 days. Risk is read from task.json; runs with no readable risk are excluded from both numerator and denominator."
      >
        <DegradedNote status={env ? { degraded: env.degraded, error: env.error } : { degraded: false, error: null }} what="Review coverage" />
        {coverage ? (
          <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
            <Stat label="Runs total" value={fmtInt(coverage.runs_total)} />
            <Stat label="Required a review" value={fmtInt(coverage.runs_requiring_review)} />
            <Stat label="Have a review" value={fmtInt(coverage.runs_with_review)} />
            <Stat label="Missing a review" value={fmtInt(coverage.runs_missing_review)} />
            <Stat label="Risk unknown" value={fmtInt(coverage.risk_unknown)} />
            <Stat label="Coverage ratio" value={ratioLabel(coverage.ratio)} />
          </div>
        ) : null}
        {coverage?.note ? <p className="mt-3 text-xs text-text-3">{coverage.note}</p> : null}
      </PanelCard>

      <PanelCard
        eyebrow="Verdicts · live"
        title={project ? `Reviews in ${project}` : 'All reviews'}
        description="Newest first. Each row links to its five-band work item; a stale review is an amber chip, never an approval."
        action={
          <div className="flex flex-wrap items-center gap-2">
            <select value={project} onChange={(e) => setParam('project', e.target.value)} aria-label="Project" className="h-9 rounded-control border border-line bg-surface-2 px-3 text-sm text-text outline-none focus:border-primary">
              <option value="">all projects</option>
              {PROJECTS.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
            <select value={verdict} onChange={(e) => setParam('verdict', e.target.value)} aria-label="Verdict" className="h-9 rounded-control border border-line bg-surface-2 px-3 text-sm text-text outline-none focus:border-primary">
              <option value="">all verdicts</option>
              {verdicts.map((v) => <option key={v} value={v}>{statusLabel(v)}</option>)}
            </select>
            <select value={severity} onChange={(e) => setParam('severity', e.target.value)} aria-label="Severity" className="h-9 rounded-control border border-line bg-surface-2 px-3 text-sm text-text outline-none focus:border-primary">
              <option value="">all severities</option>
              {severities.map((s) => <option key={s} value={s}>{s}</option>)}
            </select>
            <button type="button" onClick={() => void reviews.refetch()} className="inline-flex h-9 items-center gap-1 rounded-control border border-line bg-surface-2 px-3 text-sm font-medium text-text">
              <RefreshCw size={13} /> Refresh
            </button>
          </div>
        }
      >
        <DegradedNote status={{ degraded: false, error: null }} what="Review list" />
        {reviews.isLoading ? (
          <EmptyNote>Loading reviews…</EmptyNote>
        ) : items.length === 0 ? (
          <EmptyNote>No review.json rows match this filter.</EmptyNote>
        ) : (
          <ul className="space-y-2">
            {items.map((r) => <ReviewRow key={`${r.project}/${r.task_id}`} review={r} />)}
          </ul>
        )}
      </PanelCard>
    </>
  );
}

function ReviewRow({ review }: { review: TeamReview }) {
  const href = review.href ?? `/projects/${encodeURIComponent(review.project ?? '')}/work/${encodeURIComponent(review.task_id ?? '')}`;
  return (
    <li className="rounded-[12px] border border-line-2 bg-surface px-4 py-3 shadow-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span className="min-w-0 flex-1 truncate font-mono text-[13px] text-text">{review.task_id ?? '—'}</span>
        {review.project ? <Badge label={review.project} tone="slate" /> : null}
        {review.verdict ? <Badge label={statusLabel(review.verdict)} tone={VERDICT_TONE[review.verdict] ?? 'slate'} /> : null}
        {review.reviewer ? <Badge label={`reviewer ${review.reviewer}`} tone="violet" /> : null}
        {(review.blocking ?? 0) > 0 ? <Badge label={`${review.blocking} blocking`} tone="red" /> : null}
        {review.stale === true ? <Badge label="stale" tone="amber" /> : null}
        <Link to={href} className="inline-flex items-center gap-1 text-xs font-medium text-primary hover:underline">
          Work item <ChevronRight size={13} />
        </Link>
      </div>
      <div className="mt-1 flex flex-wrap items-center gap-2 text-xs text-text-3">
        <span>major {fmtInt(review.major)}</span>
        <span>minor {fmtInt(review.minor)}</span>
        <span>nit {fmtInt(review.nit)}</span>
        {review.reviewed_commit ? <span className="font-mono">reviewed {review.reviewed_commit}</span> : null}
        {review.created_at ? <span>{fmtRelative(review.created_at)}</span> : null}
      </div>
      {review.stale === true ? (
        <p className="mt-1 text-xs text-[#E79800]">This review is of commit {review.reviewed_commit ?? '?'}; the run produced {review.result_commit ?? '?'}.</p>
      ) : null}
      {review.summary ? <p className="mt-1 text-sm text-text-2">{review.summary}</p> : null}
    </li>
  );
}
