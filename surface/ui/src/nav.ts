// Pure, JSX-free navigation transforms over the generated registry.
//
// The project list used to be a hand-maintained array in shell.tsx. It drifted from
// projects.yaml: a project added to the registry and provisioned on the server did not
// appear in the sidebar until someone edited this file too.
// `scripts/gen-project-nav.py` writes `registry.generated.ts` from
// projects.yaml at build time; this module turns that data into the nav, so the
// sidebar is both instant and correct. Icons stay hand-mapped because lucide-react
// components cannot come from a YAML file without importing the whole icon set.
import type { ComponentType } from 'react';
import {
  Activity,
  BookOpen,
  Boxes,
  Building2,
  Cpu,
  FlaskConical,
  FolderKanban,
  Gauge,
  Globe,
  Network,
  Palette,
} from 'lucide-react';
import type { RegistryProject } from './registry.generated';

export type NavIcon = ComponentType<{ size?: number; className?: string }>;

export interface NavEntry {
  id: string;
  name: string;
  kind: string;
  status: string;
  parent: string | null;
  icon: NavIcon;
  indented: boolean;
  planned: boolean;
}

export interface Tab {
  kind: 'overview' | 'domain' | 'overflow';
  id: string;
  label: string;
  summary: string | null;
  overflowCount: number;
}

/**
 * The explicit id -> icon map. A project id with no entry falls back to
 * `FolderKanban`, so a newly-added project appears immediately with a generic icon
 * rather than failing to render. Correct and complete beats pretty and absent.
 */
const ICONS: Record<string, NavIcon> = {
  harbor: Building2,
  beacon: FlaskConical,
  ledger: Network,
  kiln: Gauge,
  lumen: Globe,
  quill: Palette,
  almanac: BookOpen,
  orbit: Cpu,
  tidal: Activity,
  anvil: Boxes,
};

export function iconFor(id: string): NavIcon {
  return ICONS[id] ?? FolderKanban;
}

export function isPlanned(project: RegistryProject): boolean {
  return project.status === 'planned';
}

/**
 * Ordered navigation entries over the registry.
 *
 * Rules:
 * - registry order, never alphabetical;
 * - a project with `parent` renders immediately after its parent, indented;
 * - a `parent` naming an id that does not exist renders the child at top level;
 * - a parent cycle is broken deterministically and every cycle member renders at
 *   top level;
 * - `status: "planned"` is flagged so the sidebar can mute it.
 */
export function projectNav(projects: RegistryProject[]): NavEntry[] {
  const byId = new Map(projects.map((p) => [p.id, p]));
  const childrenOf = new Map<string, RegistryProject[]>();
  for (const p of projects) {
    if (p.parent && byId.has(p.parent)) {
      const list = childrenOf.get(p.parent) ?? [];
      list.push(p);
      childrenOf.set(p.parent, list);
    }
  }

  // Follow parent pointers to mark every node that belongs to a cycle, so a
  // cycle can be broken deterministically (all members top-level) rather than
  // recursing forever or dropping a project.
  const inCycle = new Set<string>();
  const state = new Map<string, 'visiting' | 'done'>();
  const stack: string[] = [];
  const dfs = (id: string) => {
    const s = state.get(id);
    if (s === 'done') return;
    if (s === 'visiting') {
      const start = stack.indexOf(id);
      for (let i = start; i < stack.length; i += 1) inCycle.add(stack[i]);
      return;
    }
    state.set(id, 'visiting');
    stack.push(id);
    const p = byId.get(id);
    if (p?.parent && byId.has(p.parent)) dfs(p.parent);
    stack.pop();
    state.set(id, 'done');
  };
  for (const id of byId.keys()) dfs(id);

  const emitted = new Set<string>();
  const entries: NavEntry[] = [];
  const push = (p: RegistryProject, indented: boolean) => {
    if (emitted.has(p.id)) return;
    emitted.add(p.id);
    entries.push({
      id: p.id,
      name: p.name,
      kind: p.kind,
      status: p.status,
      parent: p.parent ?? null,
      icon: iconFor(p.id),
      indented,
      planned: isPlanned(p),
    });
  };
  const pushChildren = (parentId: string) => {
    for (const child of childrenOf.get(parentId) ?? []) {
      if (!inCycle.has(child.id)) {
        push(child, true);
        pushChildren(child.id);
      }
    }
  };

  for (const p of projects) {
    if (emitted.has(p.id)) continue;
    if (inCycle.has(p.id)) {
      push(p, false);
      continue;
    }
    if (p.parent && byId.has(p.parent)) {
      // A real child: it is emitted immediately after its parent, not at its
      // own registry position, so skip it here.
      continue;
    }
    push(p, false);
    pushChildren(p.id);
  }

  return entries;
}

/**
 * The project-level tab list: Overview first, then at most eight domain tabs in
 * registry order, then one `+N more` overflow entry for the rest.
 */
export function domainTabs(projects: RegistryProject[], id: string): Tab[] {
  const project = projects.find((p) => p.id === id);
  const domains = project?.domains ?? [];
  const tabs: Tab[] = [
    { kind: 'overview', id: 'overview', label: 'Overview', summary: null, overflowCount: 0 },
  ];
  for (const domain of domains.slice(0, 8)) {
    tabs.push({
      kind: 'domain',
      id: domain.id,
      label: domain.name,
      summary: domain.summary ?? null,
      overflowCount: 0,
    });
  }
  if (domains.length > 8) {
    const overflow = domains.length - 8;
    tabs.push({
      kind: 'overflow',
      id: '__overflow__',
      label: `+${overflow} more`,
      summary: null,
      overflowCount: overflow,
    });
  }
  return tabs;
}
