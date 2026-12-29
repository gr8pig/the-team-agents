// The project page's domain tab strip and the per-domain view it switches to.
//
// The strip reuses `.team-subnav` / `.team-tab` (the same second-level nav the
// Team pages use), so the surface gains no new visual idiom. The domain is a
// query parameter (`?domain=<id>`), not a route segment: the router stays flat,
// the tab survives a refresh and the URL is linkable into a specific domain.
//
// Attribution is presented, never invented: each work row and run row shows the
// label produced by `attributionLabel`, the single place the inference wording
// lives. Unassigned work stays visible on the Overview tab, never here.
import React, { useEffect, useRef, useState } from 'react';
import { Link } from 'react-router-dom';
import { Badge, OpsHeader, PanelCard, Stat } from '../../ui';
import type { TeamProject, TeamProjectDomain } from '../../team-api';
import { CopyButton, EmptyNote, Sheet, fmtDuration, fmtInt, fmtRelative, statusLabel, statusTone } from '../team/common';
import { ProjectLinkRow } from './common';
import { domainCounts, itemsInDomain, type DomainTab } from './attribution';
import { WorkBoard } from '../work/board';
import { NewTaskSheet, type TaskDraft } from '../team/new-task';

/** The strip. Overview first, domains in registry order, then Work/Runs/Memory. */
export function DomainTabs({ project, projectId, tabs, activeId, onSelect }: {
  project: TeamProject | null;
  projectId: string;
  tabs: DomainTab[];
  activeId: string;
  onSelect: (tab: DomainTab) => void;
}) {
  const [overflowOpen, setOverflowOpen] = useState(false);
  const activeRef = useRef<HTMLAnchorElement | null>(null);

  // At 390×844 the strip scrolls horizontally without scrolling the page; the
  // active tab is brought into view on load so a deep-linked domain is visible.
  useEffect(() => {
    activeRef.current?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }, [activeId, tabs.length]);

  const domainIds = project?.domains?.map((d) => d.id) ?? [];
  const overflow = tabs.filter((t) => t.kind === 'domain' && t.id === 'domain-overflow');

  return (
    <>
      <nav aria-label="Project domains" className="team-subnav">
        {tabs.map((tab) => {
          if (tab.kind === 'domain' && tab.id === 'domain-overflow') {
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => setOverflowOpen(true)}
                className="team-tab"
              >
                {tab.label}
              </button>
            );
          }
          const isActive = tab.kind === 'overview' ? activeId === 'overview' : activeId === tab.domainId;
          const to = tab.kind === 'overview'
            ? `/projects/${projectId}`
            : tab.kind === 'section'
              ? `/projects/${projectId}#${tab.id}`
              : `/projects/${projectId}?domain=${encodeURIComponent(tab.domainId!)}`;
          return (
            <Link
              key={tab.id}
              to={to}
              onClick={() => onSelect(tab)}
              ref={isActive ? activeRef : undefined}
              aria-current={isActive ? 'page' : undefined}
              className={`team-tab${tab.kind === 'section' && tab.id === 'work' ? ' team-tab-end' : ''}`}
            >
              {tab.label}
            </Link>
          );
        })}
      </nav>

      {overflow.length > 0 ? (
        <Sheet open={overflowOpen} title="All domains" onClose={() => setOverflowOpen(false)}>
          <ul className="space-y-1">
            {domainIds.map((domainId) => {
              const domain = project?.domains?.find((d) => d.id === domainId);
              return (
                <li key={domainId}>
                  <button
                    type="button"
                    onClick={() => {
                      setOverflowOpen(false);
                      onSelect({ id: `domain-${domainId}`, label: domain?.name || domainId, kind: 'domain', domainId });
                    }}
                    className="w-full rounded-control px-3 py-2 text-left text-sm text-text-2 transition hover:bg-surface-2 hover:text-text"
                  >
                    {domain?.name || domainId}
                  </button>
                </li>
              );
            })}
          </ul>
        </Sheet>
      ) : null}
    </>
  );
}

/** One domain's own view: header, work, runs, paths and links. */
export function DomainPanel({ project, domain }: { project: TeamProject; domain: TeamProjectDomain }) {
  const [draft, setDraft] = useState<TaskDraft | undefined>();
  const counts = domainCounts(project)[domain.id] ?? null;
  const tasks = itemsInDomain(project.tasks ?? [], domain.id);
  const runs = itemsInDomain(project.runs ?? [], domain.id);

  return (
    <section className="space-y-6">
      <OpsHeader
        domain={project.name ?? project.id}
        title={domain.name ?? domain.id}
        description={domain.summary ?? `Registry domain ${domain.id} — the registry records no summary for it.`}
      >
        <Stat label="Open" value={counts?.open == null ? '—' : fmtInt(counts.open)} />
        <Stat label="Running" value={counts?.running == null ? '—' : fmtInt(counts.running)} />
        <Stat label="Recent runs" value={counts?.recent == null ? '—' : fmtInt(counts.recent)} />
        <Stat label="Failed" value={counts?.failed == null ? '—' : fmtInt(counts.failed)} />
      </OpsHeader>

      <PanelCard eyebrow="Work board" title="Work in this domain" description="The plan and results for this part of the project. Each card shows whether its domain was declared or inferred from the source."
        action={<button type="button" className="btn-primary rounded-control px-4 py-2 text-sm font-medium" onClick={() => setDraft({ project: project.id, assignee: project.profile ?? project.id, domain: domain.id })}>New task</button>}>
        <WorkBoard tasks={tasks} runs={runs} project={project.id} board={project.board ?? project.id} assignee={project.profile ?? project.id} domain={domain.id} />
      </PanelCard>
      <NewTaskSheet open={draft != null} onClose={() => setDraft(undefined)} boardOptions={[project.board ?? project.id]} defaultBoard={project.board ?? project.id} initial={draft} />

      <PanelCard
        eyebrow="Paths"
        title="Where this domain lives"
        description="The registry's own path prefixes for this domain; the path rule attributes a run whose files fall under one of these."
      >
        {(domain.paths ?? []).length === 0 ? (
          <EmptyNote>No paths recorded for this domain in the registry.</EmptyNote>
        ) : (
          <ul className="space-y-1.5">
            {(domain.paths ?? []).map((path) => (
              <li key={path} className="flex items-center gap-2">
                <span className="min-w-0 flex-1 break-all font-mono text-[12px] text-text-2">{path}</span>
                <CopyButton value={path} label="Copy" title={`Copy ${path}`} />
              </li>
            ))}
          </ul>
        )}
      </PanelCard>

      {(domain.links ?? []).length > 0 ? (
        <PanelCard
          eyebrow="Links"
          title="Where this domain is worked on"
          description="The registry's own links for this domain."
        >
          <div className="grid gap-3 sm:grid-cols-2">
            {(domain.links ?? []).map((link, i) => <ProjectLinkRow key={`${link.url ?? link.name ?? i}`} link={link} />)}
          </div>
        </PanelCard>
      ) : null}
    </section>
  );
}
