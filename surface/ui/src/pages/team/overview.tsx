// Team › Overview — the landing page.
//
// Everything on it comes from one `/api/team/overview` call whose sections can
// fail independently, so each card reports its own state instead of the page
// going blank when (say) the wallet lookup times out.
import React from 'react';
import { Link } from 'react-router-dom';
import { ExternalLink } from 'lucide-react';
import { Badge, OpsHeader, PanelCard, Stat } from '../../ui';
import { OK_STATUS, envelopeStatus, section, sectionStatus, useTeamEvents, useTeamOverview, useTeamQueue, useTeamReviews, type ContainerInfo, type HindsightStatus, type HostStats, type OverviewCounts, type TeamEvent, type WalletInfo } from '../../team-api';
import { DegradedNote, EmptyNote, Meter, fmtBytes, fmtDuration, fmtInt, fmtRelative, percentOf, statusLabel, statusTone } from './common';

// scripts/healthcheck.sh flags the oldest pending queue item at >= 10 minutes; the
// overview reuses that one threshold rather than inventing a second one.
const QUEUE_STALE_S = 600;

/** An event row's one human-readable line, whatever shape the writer used. */
function eventText(e: TeamEvent): string {
  if (typeof e.msg === 'string' && e.msg) return e.msg;
  if (typeof e.event === 'string' && e.event) return e.event;
  return JSON.stringify(e);
}

function DegradedBanner({ error }: { error: string | null }) {
  return (
    <div className="rounded-control border border-[#FFF9E5] bg-[#FFF9E5]/50 p-4 text-sm">
      <div className="font-medium text-[#E79800]">Some collectors are degraded</div>
      <div className="mt-1 text-text-2">
        {error ?? 'One or more sources below reported a failure. Each card states its own state; the rest of the page is unaffected.'}
      </div>
    </div>
  );
}

export function Page() {
  const overview = useTeamOverview();
  const events = useTeamEvents(12);
  const queue = useTeamQueue();
  const reviews = useTeamReviews({ limit: 200 });

  const env = overview.data;
  const data = env?.data ?? null;
  const host = section<HostStats>(data?.host);
  const containers = section<ContainerInfo[]>(data?.containers);
  const wallets = section<{ deepseek?: WalletInfo | null }>(data?.wallets);
  const counts = section<OverviewCounts>(data?.counts);
  const hindsight = section<HindsightStatus>(data?.hindsight);

  const queueData = queue.data?.data ?? null;
  const queueProjects = queueData?.projects ?? [];
  const queueAlert = queueProjects.some((p) => p.queue_alert === true);

  const reviewsData = reviews.data?.data ?? null;
  const coverage = reviewsData?.coverage ?? null;
  const blockingFindings = (reviewsData?.items ?? []).reduce((sum, r) => sum + (r.blocking ?? 0), 0);
  const reviewsMissing = coverage?.runs_missing_review ?? null;

  const hostData = host.ok ? host.data : null;
  const wallet = wallets.ok ? wallets.data?.deepseek ?? null : null;
  const countData = counts.ok ? counts.data : null;
  const hindsightData = hindsight.ok ? hindsight.data : null;

  const cpuPct = hostData && typeof hostData.load1 === 'number' && typeof hostData.cpu_count === 'number' && hostData.cpu_count > 0
    ? (hostData.load1 / hostData.cpu_count) * 100
    : null;
  const memUsed = hostData?.mem_used_bytes ?? hostData?.mem_used ?? null;
  const memTotal = hostData?.mem_total_bytes ?? hostData?.mem_total ?? null;
  const diskUsed = hostData?.disk_used_bytes ?? null;
  const diskTotal = hostData?.disk_total_bytes ?? null;

  return (
    <>
      <OpsHeader
        domain="Team"
        title="Your team, at a glance."
        description="See what needs your attention, follow the agents’ work, and check how the platform is running."
      >
        <Stat label="Open gates" value={fmtInt(countData?.gates_open)} />
        <Stat label="Tasks running" value={fmtInt(countData?.tasks_running)} />
        <Stat label="Tasks blocked" value={fmtInt(countData?.tasks_blocked)} />
        <Stat label="Memory facts" value={fmtInt(hindsightData?.facts_total)} />
      </OpsHeader>

      <nav aria-label="Team actions" className="flex flex-wrap gap-2">
        <Link className="btn-primary rounded-control px-4 py-2 text-sm font-medium" to="/work">Open work board</Link>
        <Link className="action-button" to="/roster">Meet the agents</Link>
        <Link className="action-button" to="/reviews">Read second-model reviews</Link>
        <Link className="action-button" to="/projects">Open a project</Link>
      </nav>

      {env?.degraded ? <DegradedBanner error={env.error} /> : null}

      {queueAlert ? (
        <div className="rounded-control border border-[#FFF9E5] bg-[#FFF9E5]/50 p-4 text-sm">
          <div className="font-medium text-[#E79800]">A worker is stopped with work waiting</div>
          <div className="mt-1 text-text-2">
            At least one runner service is not active while its queue has pending items. That is the state where work silently never runs.
          </div>
        </div>
      ) : null}

        <PanelCard
          eyebrow="Attention"
          title="What needs a human"
          description="Open gates, blocking review findings, reviews that a second model still owes, tasks that cannot move without you, and runs that failed in the last 24 hours."
        >
          <DegradedNote status={sectionStatus(counts, env)} what="Counters" />
          {counts.ok ? (
            <>
              <div className="grid gap-3 sm:grid-cols-2">
                <Stat label="Open gates" value={fmtInt(countData?.gates_open)} />
                <Stat label="Tasks blocked" value={fmtInt(countData?.tasks_blocked)} />
                <Stat label="Tasks running" value={fmtInt(countData?.tasks_running)} />
                <Stat label="Runs failed 24h" value={fmtInt(countData?.runs_failed_24h)} />
                <Stat label="Blocking findings" value={fmtInt(blockingFindings)} />
                <Stat label="Reviews missing" value={reviewsMissing == null ? '—' : fmtInt(reviewsMissing)} />
              </div>
              <div className="mt-4 flex flex-wrap gap-2">
                <Link to="/gates" className="inline-flex h-9 items-center rounded-control border border-line bg-surface-2 px-4 text-sm font-medium text-text">
                  Gates
                </Link>
                <Link to="/tasks" className="inline-flex h-9 items-center rounded-control border border-line bg-surface-2 px-4 text-sm font-medium text-text">
                  Boards
                </Link>
                <Link to="/runs" className="inline-flex h-9 items-center rounded-control border border-line bg-surface-2 px-4 text-sm font-medium text-text">
                  Runs
                </Link>
                <Link to="/work?blocking=1" className="inline-flex h-9 items-center rounded-control border border-line bg-surface-2 px-4 text-sm font-medium text-text">
                  Blocking work
                </Link>
                <Link to="/reviews?missing=1" className="inline-flex h-9 items-center rounded-control border border-line bg-surface-2 px-4 text-sm font-medium text-text">
                  Reviews
                </Link>
              </div>
            </>
          ) : null}
        </PanelCard>

      <PanelCard
        eyebrow="Host · live"
        title="Load, memory and disk"
        description="Read straight off the VPS: load average normalised by vCPU count, and the two filesystems that fill up."
      >
        <DegradedNote status={sectionStatus(host, env)} what="Host meters" />
        {host.ok ? (
          <div className="space-y-4">
            <div className="grid gap-3 sm:grid-cols-3">
              <Meter
                label="CPU load (1m)"
                value={cpuPct}
                hint={
                  typeof hostData?.load1 === 'number'
                    ? `load ${hostData.load1.toFixed(2)} / ${typeof hostData.load5 === 'number' ? hostData.load5.toFixed(2) : '—'} / ${typeof hostData.load15 === 'number' ? hostData.load15.toFixed(2) : '—'} on ${fmtInt(hostData.cpu_count)} vCPU`
                    : 'load average unavailable'
                }
              />
              <Meter
                label="Memory"
                value={percentOf(memUsed, memTotal)}
                hint={typeof memUsed === 'number' && typeof memTotal === 'number' ? `${fmtBytes(memUsed)} of ${fmtBytes(memTotal)}` : 'memory unavailable'}
              />
              <Meter
                label={`Disk${hostData?.disk_mount ? ` (${hostData.disk_mount})` : ''}`}
                value={percentOf(diskUsed, diskTotal)}
                hint={
                  typeof diskTotal === 'number'
                    ? `${fmtBytes(diskUsed)} used · ${fmtBytes(hostData?.disk_free_bytes)} free`
                    : 'disk unavailable'
                }
              />
            </div>
            <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
              <Stat label="vCPU" value={fmtInt(hostData?.cpu_count)} />
              <Stat label="Load 5m" value={typeof hostData?.load5 === 'number' ? hostData.load5.toFixed(2) : '—'} />
              <Stat label="Load 15m" value={typeof hostData?.load15 === 'number' ? hostData.load15.toFixed(2) : '—'} />
              <Stat label="Disk free" value={fmtBytes(hostData?.disk_free_bytes)} />
            </div>
          </div>
        ) : null}
      </PanelCard>

      <PanelCard
        eyebrow="Docker · live"
        title="Containers"
        description="status/health as docker reports them; a healthy stack is `hermes-control`, hindsight and postgres all up."
      >
        <DegradedNote status={sectionStatus(containers, env)} what="Container list" />
        {containers.ok ? (
          containers.data && containers.data.length > 0 ? (
            <ul className="flex flex-wrap gap-2">
              {containers.data.map((c) => (
                <li key={c.name} className="flex min-w-0 flex-col gap-1 rounded-control border border-line-2 bg-surface-2 px-3 py-2">
                  <div className="flex items-center gap-2">
                    <span className="text-sm font-medium text-text">{c.name}</span>
                    <Badge label={statusLabel(c.health ?? c.state ?? c.status)} tone={statusTone(c.health ?? c.state ?? c.status)} />
                  </div>
                  <span className="truncate font-mono text-[11px] text-text-3">{c.image ?? c.status ?? '—'}</span>
                </li>
              ))}
            </ul>
          ) : (
            <EmptyNote>No containers reported — the docker collector found none, which is itself worth a look.</EmptyNote>
          )
        ) : null}
      </PanelCard>

      <PanelCard
        eyebrow="Execution queue · live"
        title="What is actually running right now"
        description="One row per project, read from the runner's queue directories. Pending, running, failed and the oldest pending item's age — the same staleness signal healthcheck.sh alerts on."
      >
        <DegradedNote status={queue.data ? envelopeStatus(queue.data) : OK_STATUS} what="Execution queue" />
        {queue.isLoading ? (
          <EmptyNote>Loading the queue…</EmptyNote>
        ) : queueProjects.length === 0 ? (
          <EmptyNote>No runner queue reported.</EmptyNote>
        ) : (
          <ul className="space-y-2">
            {queueProjects.map((p) => {
              const q = p.queue ?? null;
              const stale = typeof q?.oldest_pending_age_s === 'number' && q.oldest_pending_age_s >= QUEUE_STALE_S;
              return (
                <li key={p.project ?? p.service ?? 'runner'} className="flex flex-wrap items-center gap-2 rounded-[12px] border border-line-2 bg-surface px-4 py-3 text-sm shadow-sm">
                  <span className="min-w-0 flex-1 truncate font-mono text-[13px] text-text">{p.project ?? p.service ?? '—'}</span>
                  <Badge label={p.service_state ?? 'unknown'} tone={p.service_state === 'active' ? 'emerald' : p.service_state === 'inactive' || p.service_state === 'failed' ? 'red' : 'slate'} />
                  <Badge label={`pending ${fmtInt(q?.pending)}`} tone={q?.pending ? 'amber' : 'slate'} />
                  {q?.deferred ? <Badge label={`waiting for schedule ${fmtInt(q.deferred)}`} tone="blue" /> : null}
                  <Badge label={`running ${fmtInt(q?.running)}`} tone={q?.running ? 'violet' : 'slate'} />
                  <Badge label={`failed ${fmtInt(q?.failed)}`} tone={q?.failed ? 'red' : 'slate'} />
                  {q?.blocked ? <Link to={`/work?project=${encodeURIComponent(p.project ?? '')}`}><Badge label={`budget waiting ${fmtInt(q.blocked)}`} tone="amber" /></Link> : null}
                  {q?.oldest_pending_age_s != null ? (
                    <span className={`text-xs ${stale ? 'text-[#E79800]' : 'text-text-3'}`}>oldest {fmtDuration(q.oldest_pending_age_s)}</span>
                  ) : null}
                  {q?.items?.filter((item) => item.state === 'deferred').map((item) => <p key={item.file} className="w-full text-xs text-text-2">{item.task_id}: {item.reason ?? 'Waiting for schedule'}{item.next_eligible_at ? ` Next eligible: ${new Date(item.next_eligible_at).toLocaleString()}.` : ''}</p>)}
                </li>
              );
            })}
          </ul>
        )}
      </PanelCard>

        <PanelCard
          eyebrow="Wallet · live"
          title="DeepSeek balance"
          description="Platform and fleet spend draw on the same wallet; the collector refreshes every five minutes."
        >
          <DegradedNote status={sectionStatus(wallets, env)} what="Wallet" />
          {wallets.ok ? (
            <div className="flex flex-wrap items-end gap-4">
              <div>
                <div className="text-[26px] font-medium leading-tight text-text">
                  {typeof wallet?.available === 'number' ? wallet.available.toFixed(2) : typeof wallet?.balance === 'number' ? wallet.balance.toFixed(2) : '—'}
                </div>
                <div className="text-xs text-text-3">{wallet?.currency ?? 'USD'} available</div>
              </div>
              <div className="text-xs text-text-3">
                {wallet?.fetched_at ? `read ${fmtRelative(wallet.fetched_at)}` : 'never read'}
              </div>
            </div>
          ) : null}
        </PanelCard>

      <PanelCard
        eyebrow="Hindsight · live"
        title="Memory"
        description="Facts and banks as the memory service reports them; the per-bank table is under Memory."
      >
        <DegradedNote status={sectionStatus(hindsight, env)} what="Hindsight" />
        {hindsight.ok ? (
          <>
            <div className="grid gap-3 sm:grid-cols-3">
              <Stat label="Status" value={<Badge label={statusLabel(hindsightData?.status)} tone={statusTone(hindsightData?.status)} />} />
              <Stat label="Facts" value={fmtInt(hindsightData?.facts_total)} />
              <Stat label="Banks" value={fmtInt(hindsightData?.banks)} />
            </div>
            <Link to="/memory" className="mt-4 inline-flex items-center gap-1 text-sm font-medium text-primary hover:underline">
              Open the banks table
            </Link>
          </>
        ) : null}
      </PanelCard>

      <PanelCard
        eyebrow="Events · live"
        title="Recent platform events"
        description="The tail of the control plane's events.jsonl — runner dispatches, gate changes, deploys."
        action={
          <Link to="/runs" className="inline-flex items-center gap-1 text-sm font-medium text-primary hover:underline">
            All runs <ExternalLink size={13} />
          </Link>
        }
      >
        <DegradedNote status={events.data ? envelopeStatus(events.data) : OK_STATUS} what="Event log" />
        {events.data?.data?.events?.length ? (
          <ul className="space-y-1.5">
            {events.data.data.events.slice(0, 12).map((e, i) => (
              <li key={`${e.ts ?? 'event'}-${i}`} className="flex flex-wrap items-baseline gap-2 rounded-control border border-line bg-surface-2 px-3 py-2 text-sm">
                <Badge label={statusLabel(e.level ?? 'info')} tone={statusTone(e.level)} />
                <span className="text-text-2">{eventText(e)}</span>
                <span className="ml-auto text-xs text-text-3">{fmtRelative(e.ts)}</span>
              </li>
            ))}
          </ul>
        ) : events.isLoading ? (
          <EmptyNote>Loading…</EmptyNote>
        ) : (
          <EmptyNote>No events reported.</EmptyNote>
        )}
      </PanelCard>
    </>
  );
}
