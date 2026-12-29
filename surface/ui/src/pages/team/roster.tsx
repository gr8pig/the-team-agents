// Team › Roster — who is on the team and what each of them is for.
//
// The registry (`registry.generated.ts`, generated from profiles/<name>/SOUL.md in
// the-team) is the source of truth for who exists and what each of them is for. The live
// half (gateway state, running bank, runner users, engine versions) comes from
// `/api/team/team`. A profile the platform reports but the registry does not know about
// still renders with the honest "not in the in-repo role map" fallback, and a registry
// profile with no running gateway renders as "gateway down" rather than disappearing.
import React, { useState } from 'react';
import { Link } from 'react-router-dom';
import { Badge, OpsHeader, PanelCard, Stat } from '../../ui';
import { section, sectionStatus, useTeamRoster, type TeamProfile, type TeamRunner } from '../../team-api';
import { DegradedNote, EmptyNote, fmtDuration, fmtInt } from './common';
import { PROFILES } from '../../registry.generated';
import { NewTaskSheet, type TaskDraft } from './new-task';
import { AgentTools } from './capabilities';

const BANK_NOTE = 'The Hindsight bank this profile reads and writes; a profile without a bank cannot recall or record.';
// scripts/healthcheck.sh flags the oldest pending queue item at >= 10 minutes; the
// roster reuses that one threshold rather than inventing a second one.
const QUEUE_STALE_S = 600;

function serviceTone(state?: string | null): 'emerald' | 'red' | 'slate' {
  if (state === 'active') return 'emerald';
  if (state === 'inactive' || state === 'failed') return 'red';
  return 'slate';
}

export function Page() {
  const [draft, setDraft] = useState<(TaskDraft & { board: string }) | undefined>();
  const roster = useTeamRoster();
  const env = roster.data;
  const data = env?.data ?? null;
  const profiles = section<TeamProfile[]>(data?.profiles);
  const runners = section<TeamRunner[]>(data?.runners);
  const engines = section<{ claude_version?: string | null; codex_version?: string | null }>(data?.engines);

  const profileList = profiles.ok ? profiles.data ?? [] : [];
  const runnerList = runners.ok ? runners.data ?? [] : [];
  const withGateway = profileList.filter((p) => p.gateway_running === true).length;
  const liveByName = new Map(profileList.map((p) => [p.name, p]));
  const registryNames = new Set(PROFILES.map((p) => p.name));

  // One row per registry profile, then any live profile the registry does not know about.
  // `role` carries the registry's role when the profile is known; `description` only exists
  // on the unknown live rows so their platform-provided prose is not thrown away.
  const rosterRows = [
    ...PROFILES.map((profile) => {
      const live = liveByName.get(profile.name);
      return {
        name: profile.name,
        project: profile.project,
        role: profile.role,
        note: profile.note,
        bank: live?.bank ?? profile.bank ?? null,
        gateway: live ? (live.gateway_running ?? null) : null,
        description: null,
      };
    }),
    ...profileList
      .filter((p) => !registryNames.has(p.name))
      .map((p) => ({ name: p.name, project: null, role: null, note: null, bank: p.bank ?? null, gateway: p.gateway_running ?? null, description: p.description ?? null })),
  ];

  return (
    <>
      <OpsHeader
        domain="Team"
        title="Meet the team."
        description="See what each agent handles, open its work, or prepare a brief. Each project keeps its own shared memory and working environment."
      >
        <Stat label="Profiles" value={fmtInt(PROFILES.length)} />
        <Stat label="Gateways up" value={profiles.ok ? fmtInt(withGateway) : '—'} />
        <Stat label="Runner users" value={runners.ok ? fmtInt(runnerList.length) : '—'} />
        <Stat label="Claude Code" value={engines.ok ? engines.data?.claude_version ?? '—' : '—'} />
      </OpsHeader>

      <PanelCard
        eyebrow="Hermes · live"
        title="Agents and responsibilities"
        description="Choose an agent by what it does. Availability is reported by the platform."
      >
        <DegradedNote status={sectionStatus(profiles, env)} what="Profile list" />
        <div className="grid gap-4 md:grid-cols-2">
          {rosterRows.map((row) => {
            const known = row.role != null;
            const gatewayBadge = <Badge label={row.gateway === true ? 'Gateway running' : row.gateway === false ? 'Gateway stopped' : 'Gateway unknown'} tone={row.gateway === true ? 'emerald' : row.gateway === false ? 'red' : 'slate'} />;
            return (
              <article key={row.name} className="border-b border-line-2 py-4">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-mono text-sm font-medium text-text">{row.name}</span>
                  {gatewayBadge}
                  {row.bank ? <Badge label={`bank ${row.bank}`} tone="blue" /> : <Badge label="no bank" tone="amber" />}
                </div>
                <div className="mt-2 text-sm font-medium text-text">{known ? row.role : 'Not in the in-repo role map'}</div>
                <p className="mt-1 text-sm text-text-2">
                  {known ? row.note : 'This profile exists on the platform but has no SOUL-derived description in the registry. Add a SOUL.md under profiles/ rather than guessing.'}
                </p>
                {row.description ? <p className="mt-2 font-mono text-[11px] text-text-3">{row.description}</p> : null}
                <div className="mt-4 flex flex-wrap items-center gap-2">
                  <Link to={row.project ? `/projects/${row.project}#work` : `/tasks?assignee=${encodeURIComponent(row.name)}`} className="action-button">View work</Link>
                  <button type="button" className="action-button" onClick={() => setDraft({ project: row.project ?? 'harbor', board: row.project ?? 'harbor', assignee: row.name })}>Assign task</button>
                </div>
              </article>
            );
          })}
        </div>
        <p className="mt-4 text-xs text-text-3">{BANK_NOTE}</p>
      </PanelCard>

      <AgentTools profiles={rosterRows.map((row) => row.name)} />

      <PanelCard
        eyebrow="Runners · live"
        title="Runner users"
        description="One account per project; work executes in a worktree under it, never in the repository the founder has open."
      >
        <DegradedNote status={sectionStatus(runners, env)} what="Runner list" />
        {runners.ok ? (
          runnerList.length === 0 ? (
            <EmptyNote>No runner users reported.</EmptyNote>
          ) : (
            <div className="grid gap-3 sm:grid-cols-2">
              {runnerList.map((r) => (
                <article key={r.user} className="rounded-control border border-line bg-surface-2 px-4 py-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-sm font-medium text-text">{r.user}</span>
                    {r.project ? <Badge label={r.project} tone="slate" /> : null}
                    {r.service_state ? <Badge label={r.service_state} tone={serviceTone(r.service_state)} /> : null}
                    <Badge label={r.repo_present === true ? 'repo present' : r.repo_present === false ? 'no repo yet' : 'repo unknown'} tone={r.repo_present === true ? 'emerald' : r.repo_present === false ? 'amber' : 'slate'} />
                  </div>
                  <dl className="mt-2 space-y-1 text-xs text-text-2">
                    <div className="flex gap-2"><dt className="text-text-3">home</dt><dd className="truncate font-mono">{r.home ?? '—'}</dd></div>
                    <div className="flex gap-2"><dt className="text-text-3">claude</dt><dd className="font-mono">{r.engine_claude ?? '—'}</dd></div>
                    <div className="flex gap-2"><dt className="text-text-3">codex</dt><dd className="font-mono">{r.engine_codex ?? '—'}</dd></div>
                  </dl>
                  {r.queue ? (
                    <div className="mt-2 flex flex-wrap items-center gap-1.5 text-xs text-text-2">
                      <span className="text-text-3">queue</span>
                      <Badge label={`pending ${fmtInt(r.queue.pending)}`} tone={r.queue.pending ? 'amber' : 'slate'} />
                      {r.queue.deferred ? <Badge label={`waiting for schedule ${fmtInt(r.queue.deferred)}`} tone="blue" /> : null}
                      <Badge label={`running ${fmtInt(r.queue.running)}`} tone={r.queue.running ? 'violet' : 'slate'} />
                      <Badge label={`failed ${fmtInt(r.queue.failed)}`} tone={r.queue.failed ? 'red' : 'slate'} />
                      {r.queue.blocked ? <Badge label={`budget waiting ${fmtInt(r.queue.blocked)}`} tone="amber" /> : null}
                      <Badge label={`done ${fmtInt(r.queue.done)}`} tone="slate" />
                      {typeof r.queue.oldest_pending_age_s === 'number' && r.queue.oldest_pending_age_s >= QUEUE_STALE_S ? (
                        <Badge label={`oldest pending ${fmtDuration(r.queue.oldest_pending_age_s)}`} tone="amber" />
                      ) : null}
                    </div>
                  ) : null}
                  {r.concurrency ? (
                    <div className="mt-2 text-xs text-text-2">
                      concurrency <span className="font-mono">{fmtInt(r.concurrency.in_flight)} / {fmtInt(r.concurrency.limit)}</span>
                    </div>
                  ) : null}
                </article>
              ))}
            </div>
          )
        ) : null}
      </PanelCard>

      <PanelCard
        eyebrow="Engines · live"
        title="Coding engine versions"
        description="The Claude Code and Codex versions installed for the runner accounts."
      >
        <DegradedNote status={sectionStatus(engines, env)} what="Engine versions" />
        {engines.ok ? (
          <div className="grid gap-3 sm:grid-cols-2">
            <Stat label="Claude Code" value={engines.data?.claude_version ?? '—'} />
            <Stat label="Codex" value={engines.data?.codex_version ?? '—'} />
          </div>
        ) : null}
        {env?.error ? <p className="mt-3 text-xs text-text-3">Collector note: {env.error}</p> : null}
        <p className="mt-3 text-xs text-text-3">
          An unreported value is shown as unknown rather than assumed healthy; gateway state comes from the platform's own service list.
        </p>
      </PanelCard>
      <NewTaskSheet open={draft != null} onClose={() => setDraft(undefined)} boardOptions={draft ? [draft.board] : []} defaultBoard={draft?.board} initial={draft} />
    </>
  );
}
