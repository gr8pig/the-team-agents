// Domain attribution presentation rules for the project page.
//
// Attribution itself is computed by the API (collectors.attribute):
// a task or run arrives already carrying `domain: { id, source, evidence } | null`.
// This module is presentation only — it derives tabs, buckets, counts and the
// inference wording so that wording cannot drift between the project page, the
// work board and the work-item page. It is JSX-free and unit-tested with Node.

/** The domain attribution the API attaches to one work item or run. */
export interface DomainRef {
  id: string;
  source: 'declared' | 'paths' | 'labels';
  evidence?: string | null;
}

/** Anything the surface can attribute to a domain. */
export interface DomainCarrier {
  domain?: DomainRef | null;
}

/** One entry of the project tab strip. */
export interface DomainTab {
  id: string;
  label: string;
  kind: 'overview' | 'domain' | 'section';
  domainId?: string | null;
}

/** The counts one domain tab renders in its header, or null when a source failed. */
export interface DomainCount {
  open: number | null;
  running: number | null;
  recent: number | null;
  failed: number | null;
  tasks: number | null;
  runs: number | null;
}

/** The registry's own kind order; anything else is grouped as "Other". */
const KIND_ORDER = ['product', 'research-programme', 'studio', 'subproject'] as const;

const OVERVIEW: DomainTab = { id: 'overview', label: 'Overview', kind: 'overview' };
const TRAILING: DomainTab[] = [
  { id: 'work', label: 'Work', kind: 'section' },
  { id: 'runs', label: 'Runs', kind: 'section' },
  { id: 'memory', label: 'Memory', kind: 'section' },
];

/** A domain that declares no registry row is drawn by its raw id, never dropped. */
export interface ProjectDomainLike {
  id: string;
  name?: string | null;
  summary?: string | null;
}

export interface ProjectTabsLike {
  domains?: ProjectDomainLike[] | null;
}

/**
 * The tab strip for one project: Overview, then domains in registry order, then
 * the cross-domain Work / Runs / Memory sections. More than eight domains render
 * the first eight plus one `+N` overflow entry (the Sheet lists the rest). A null
 * project (degraded detail) or a project with no domains renders Overview alone.
 */
export function tabsFor(project: ProjectTabsLike | null): DomainTab[] {
  if (project == null) return [OVERVIEW];
  const domains = project.domains ?? [];
  if (domains.length === 0) return [OVERVIEW, ...TRAILING];
  const visible: DomainTab[] = domains.slice(0, 8).map((d) => ({
    id: `domain-${d.id}`,
    label: d.name || d.id,
    kind: 'domain' as const,
    domainId: d.id,
  }));
  const overflow = domains.length - visible.length;
  if (overflow > 0) {
    visible.push({
      id: 'domain-overflow',
      label: `+${overflow}`,
      kind: 'domain' as const,
    });
  }
  return [OVERVIEW, ...visible, ...TRAILING];
}

/** Items attributed to one domain, regardless of which rule attributed them. */
export function itemsInDomain<T extends DomainCarrier>(items: T[], id: string): T[] {
  return items.filter((item) => item.domain?.id === id);
}

/** Items no rule could attribute, both `domain: null` and an absent domain. */
export function unassigned<T extends DomainCarrier>(items: T[]): T[] {
  return items.filter((item) => item.domain == null);
}

/**
 * The single place the inference wording is produced. An inferred attribution is
 * never presented identically to a declared one, and a missing attribution renders
 * nothing (the caller draws no "unknown" label of its own).
 */
export function attributionLabel(ref: DomainRef | null | undefined): string | null {
  if (ref == null || !ref.id) return null;
  if (ref.source === 'paths') return `${ref.id} · from files changed`;
  if (ref.source === 'labels') return `${ref.id} · from labels`;
  return ref.id;
}

const DONE_STATES = new Set(['done', 'closed', 'succeeded', 'success', 'ok', 'healthy']);
const RUNNING_STATES = new Set(['running', 'in_progress']);
const FAILED_STATES = new Set(['failed', 'error', 'unhealthy', 'stopping']);

/**
 * Domain counts over the tasks and runs a project row carries. A source that is
 * absent (a failed collector) yields `null` for its counts, never a confident 0.
 */
export function domainCounts(project: ProjectCountsLike | null): Record<string, DomainCount> {
  const ids = project?.domains?.map((d) => d.id) ?? [];
  const tasks = project?.tasks ?? null;
  const runs = project?.runs ?? null;
  const out: Record<string, DomainCount> = {};
  for (const id of ids) {
    const taskCarriers: DomainCountTask[] = (tasks ?? []) as DomainCountTask[];
    const runCarriers: DomainCountRun[] = (runs ?? []) as DomainCountRun[];
    const inDomain = taskCarriers.filter((t) => (t as DomainCarrier).domain?.id === id);
    const inRuns = runCarriers.filter((r) => (r as DomainCarrier).domain?.id === id);
    const open = tasks === null ? null
      : inDomain.reduce((n, t) => n + (t.status && !DONE_STATES.has(String(t.status).toLowerCase()) ? 1 : 0), 0);
    const running = tasks === null ? null
      : inDomain.reduce((n, t) => n + (t.status && RUNNING_STATES.has(String(t.status).toLowerCase()) ? 1 : 0), 0);
    const recent = runs === null ? null : inRuns.length;
    const failed = runs === null ? null
      : inRuns.reduce((n, r) => n + (r.status && FAILED_STATES.has(String(r.status).toLowerCase()) ? 1 : 0), 0);
    out[id] = { open, running, recent, failed, tasks: tasks === null ? null : inDomain.length, runs: runs === null ? null : inRuns.length };
  }
  return out;
}

interface DomainCountTask {
  status?: string | null;
}

interface DomainCountRun {
  status?: string | null;
}

interface ProjectCountsLike {
  domains?: ProjectDomainLike[] | null;
  tasks?: (DomainCountTask & DomainCarrier)[] | null;
  runs?: (DomainCountRun & DomainCarrier)[] | null;
}

/** A kind unknown to the registry is grouped under "Other", never dropped. */
export interface KindGroupLike {
  kind?: string | null;
}

export interface KindGroup {
  kind: string;
  label: string;
}

/** The index grouping order: product, research-programme, studio, subproject, Other. */
export function kindGroups(rows: KindGroupLike[]): KindGroup[] {
  const present = new Set<string>();
  for (const row of rows) {
    const kind = (row.kind ?? '').trim().toLowerCase();
    if (kind) present.add(kind);
  }
  const groups: KindGroup[] = [];
  for (const kind of KIND_ORDER) {
    if (present.has(kind)) {
      present.delete(kind);
      groups.push({ kind, label: labelForKind(kind) });
    }
  }
  if (present.size > 0) {
    groups.push({ kind: 'other', label: 'Other' });
  }
  return groups;
}

/** Which group a single row lands in. */
export function kindGroupId(kind: string | null | undefined): string {
  const value = (kind ?? '').trim().toLowerCase();
  return KIND_ORDER.includes(value as (typeof KIND_ORDER)[number]) ? value : 'other';
}

function labelForKind(kind: string): string {
  return kind === 'research-programme' ? 'Research programmes'
    : kind === 'subproject' ? 'Sub-projects'
    : kind === 'product' ? 'Products'
    : kind === 'studio' ? 'Studios'
    : 'Other';
}
