// Projects › index — the registry, one card per project.
//
// The rows come from `/api/team/projects`, which reads `projects.yaml` (the single
// source of truth for what a project *is*) and rolls in the kanban, runner and
// Hindsight collectors for the counts. Each rollup can fail on its own, so a card
// draws `—` for the number it could not get and names the source under the grid
// rather than pretending the project has no board, no runs and no memory.
import React from 'react';
import { Link } from 'react-router-dom';
import { CornerDownRight } from 'lucide-react';
import { Badge, OpsHeader, PanelCard, Stat } from '../../ui';
import { section, sectionStatus, useTeamProjects, type TeamProject } from '../../team-api';
import { DegradedNote, EmptyNote, fmtInt, fmtRelative, statusLabel, statusTone } from '../team/common';
import { ProjectChips, repoHost, subprojectRefs } from './common';
import { kindGroupId, kindGroups } from './attribution';

/** One labelled reading on a card; a missing rollup reads as `—`, never as 0. */
function Metric({ label, value, title }: { label: string; value: React.ReactNode; title?: string }) {
  return (
    <div title={title} className="min-w-0">
      <div className="text-[11px] uppercase tracking-[0.08em] text-text-3">{label}</div>
      <div className="mt-0.5 truncate text-sm text-text">{value}</div>
    </div>
  );
}

function ProjectCard({ project, byId }: { project: TeamProject; byId: Map<string, TeamProject> }) {
  const host = repoHost(project.repo?.remote);
  const subprojects = subprojectRefs(project, byId);
  const degraded = (project.degraded_sources ?? []).filter((s): s is string => typeof s === 'string' && s.length > 0);
  const openTasks = typeof project.open_tasks === 'number' ? project.open_tasks : null;
  const runningTasks = typeof project.running_tasks === 'number' ? project.running_tasks : null;
  const failedRuns = typeof project.runs_failed === 'number' ? project.runs_failed : null;
  const domainCount = project.domains?.length ?? 0;
  const planned = (project.status ?? '').toLowerCase() === 'planned';

  return (
    <article className={`flex flex-col overflow-hidden rounded-card border border-line-2 bg-surface shadow-sm transition hover:border-primary${planned ? ' opacity-70' : ''}`}>
      {/* The card is the link; the sub-project rows below are their own links, so
          they cannot be nested inside it. */}
      <Link to={`/projects/${project.id}`} className="block min-w-0 p-5">
        <div className="flex flex-wrap items-start justify-between gap-2">
          <div className="min-w-0">
            <h2 className="truncate text-sm font-medium text-text">{project.name ?? project.id}</h2>
            <div className="mt-0.5 truncate font-mono text-[11px] text-text-3">{project.id}</div>
          </div>
          <div className="flex flex-wrap items-center gap-1.5">
            <ProjectChips project={project} domainCount={domainCount} />
          </div>
        </div>
        <p className="mt-2 text-sm text-text-2">{project.tagline ?? 'No tagline in the registry.'}</p>
        {planned ? (
          <p className="mt-2 text-xs text-text-3">Planned — no work has started.</p>
        ) : null}
        <div className="mt-4 grid grid-cols-2 gap-3 sm:grid-cols-3">
          <Metric label="Board" value={project.board ?? '—'} />
          <Metric label="Open tasks" value={fmtInt(openTasks)} />
          <Metric label="Running" value={fmtInt(runningTasks)} />
          <Metric label="Bank facts" value={fmtInt(project.bank_facts)} title={project.bank ? `Hindsight bank ${project.bank}` : undefined} />
          <Metric label="Runs (24h)" value={fmtInt(project.runs_recent)} />
          <Metric
            label="Repo"
            value={host ?? 'no remote'}
            title={project.repo?.remote ?? 'No remote recorded in the registry'}
          />
        </div>
        {failedRuns != null && failedRuns > 0 ? (
          <div className="mt-3 flex flex-wrap items-center gap-1.5">
            <Badge label={`${failedRuns} failed run${failedRuns === 1 ? '' : 's'}`} tone="red" />
          </div>
        ) : null}
        {degraded.length > 0 ? (
          <div className="mt-3 flex flex-wrap items-center gap-1.5">
            <span title={`No reading for: ${degraded.join(', ')}`}>
              <Badge label={`${degraded.length} source${degraded.length === 1 ? '' : 's'} degraded`} tone="amber" />
            </span>
            <span className="text-xs text-text-3">{degraded.join(' · ')}</span>
          </div>
        ) : null}
      </Link>

      {subprojects.length > 0 ? (
        <div className="mt-auto border-t border-line px-5 py-3">
          <div className="mb-2 text-[11px] uppercase tracking-[0.08em] text-text-3">Sub-projects</div>
          <div className="flex flex-col gap-1">
            {subprojects.map((sub) => (
              <Link
                key={sub.id}
                to={`/projects/${sub.id}`}
                className="ml-3 flex min-w-0 items-center gap-2 rounded-control px-2 py-1.5 text-sm text-text-2 transition hover:bg-surface-2 hover:text-text"
              >
                <CornerDownRight size={13} className="shrink-0 text-text-3" />
                <span className="min-w-0 flex-1 truncate">{sub.name}</span>
                {sub.known ? <Badge label="sub-project" tone="slate" /> : <Badge label="not in registry" tone="amber" />}
              </Link>
            ))}
          </div>
        </div>
      ) : null}
    </article>
  );
}

export function Page() {
  const projects = useTeamProjects();
  const env = projects.data;
  const data = env?.data ?? null;
  const listed = section<TeamProject[]>(data?.projects);

  const rows = listed.ok ? listed.data ?? [] : [];
  const byId = new Map(rows.map((p) => [p.id, p]));
  // A sub-project is drawn under its parent, never as a card of its own.
  const orphanSubs = rows.filter((p) => (p.parent ?? '').trim() && !byId.has((p.parent ?? '').trim()));
  const primary = rows.filter((p) => !(p.parent ?? '').trim());
  const cards = [...primary, ...orphanSubs];
  const groups = kindGroups(cards);
  const active = rows.filter((p) => (p.status ?? '').toLowerCase() === 'active').length;
  const openTasks = rows.reduce((sum, p) => sum + (typeof p.open_tasks === 'number' ? p.open_tasks : 0), 0);
  const runningTasks = rows.reduce((sum, p) => sum + (typeof p.running_tasks === 'number' ? p.running_tasks : 0), 0);
  const facts = rows.reduce((sum, p) => sum + (typeof p.bank_facts === 'number' ? p.bank_facts : 0), 0);
  const updated = typeof data?.updated === 'string' ? data.updated : null;

  return (
    <>
      <OpsHeader
        domain="Projects"
        title="Everything the team runs, one card per project."
        description="The registry in projects.yaml is the source of truth for what each project is: its roots, repository, runner account, kanban board and Hindsight bank. The counts beside each name are rolled up from the kanban, runner and memory collectors, so a card with a degraded source says so instead of showing a zero."
      >
        <Stat label="Projects" value={listed.ok ? fmtInt(rows.length) : '—'} />
        <Stat label="Active" value={listed.ok ? fmtInt(active) : '—'} />
        <Stat label="Open tasks" value={listed.ok ? fmtInt(openTasks) : '—'} />
        <Stat label="Running" value={listed.ok ? fmtInt(runningTasks) : '—'} />
      </OpsHeader>

      <PanelCard
        eyebrow="Registry · live"
        title="Projects"
        description={
          listed.ok
            ? `${fmtInt(rows.length)} registered projects, ${fmtInt(facts)} bank facts across them${updated ? ` · registry updated ${fmtRelative(updated)}` : ''}. Tap a card for its tasks, runs, memory and links.`
            : 'Read from the control plane, which loads projects.yaml from the deploy root.'
        }
      >
        <DegradedNote status={sectionStatus(listed, env)} what="The project registry" />
        {projects.isLoading ? (
          <EmptyNote>Loading the project registry…</EmptyNote>
        ) : rows.length === 0 ? (
          <EmptyNote>
            No projects reported. Either projects.yaml is missing on the VPS or the control plane has not been
            restarted since it was added — GET /api/team/projects answers with the reason.
          </EmptyNote>
        ) : (
          <div className="space-y-8">
            {groups.map((group) => {
              const members = cards
                .filter((p) => kindGroupId(p.kind) === group.kind)
                .sort((a, b) => {
                  const aPlanned = (a.status ?? '').toLowerCase() === 'planned' ? 1 : 0;
                  const bPlanned = (b.status ?? '').toLowerCase() === 'planned' ? 1 : 0;
                  return aPlanned - bPlanned;
                });
              return (
                <section key={group.kind}>
                  <h3 className="mb-3 text-xs font-medium uppercase tracking-[0.08em] text-text-3">{group.label}</h3>
                  <div className="grid gap-3 lg:grid-cols-2">
                    {members.map((p) => <ProjectCard key={p.id} project={p} byId={byId} />)}
                  </div>
                </section>
              );
            })}
          </div>
        )}
        {orphanSubs.length > 0 ? (
          <p className="mt-3 text-xs text-text-3">
            {orphanSubs.map((p) => `${p.name ?? p.id} names a parent (${p.parent}) that is not in the registry, so it is drawn as a card of its own.`).join(' ')}
          </p>
        ) : null}
      </PanelCard>

      <PanelCard
        eyebrow="How to read this"
        title="A count is only as good as the collector behind it"
        description="Three separate sources feed these cards, and each one can fail without taking the page down."
      >
        <ul className="list-inside list-disc space-y-1.5 text-sm text-text-2">
          <li><span className="font-mono text-[12px]">open_tasks</span> / <span className="font-mono text-[12px]">running_tasks</span> come from the project's kanban board read-only from the control plane.</li>
          <li><span className="font-mono text-[12px]">runs_recent</span> / <span className="font-mono text-[12px]">runs_failed</span> come from the runner accounts' <span className="font-mono text-[12px]">state.json</span> and <span className="font-mono text-[12px]">result.json</span> files for that project id.</li>
          <li><span className="font-mono text-[12px]">bank_facts</span> comes from the Hindsight bank the registry names for the project.</li>
          <li>A dash (—) means the collector for that field failed; the field is listed in the degraded badge on the card and the project row itself still renders. Project status is the registry's own word ({statusLabel('active')} or {statusLabel('planned')}) and does not depend on any collector.</li>
          <li>Rolled-up numbers are context, not evidence: anything that moves a gate is re-read from the board, the run log or the bank itself (see Memory and Runs).</li>
        </ul>
      </PanelCard>
    </>
  );
}
