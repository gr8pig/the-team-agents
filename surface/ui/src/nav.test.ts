// Node's own test runner, no framework: `node --test src/nav.test.ts`.
//
// The import carries the `.ts` extension because Node's type stripping resolves what is on
// disk, not what tsc would emit (the UI's tsconfig allows it with noEmit). Keep this file
// JSX-free and enum-free so it runs without a build step.
import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import { Building2, FolderKanban } from 'lucide-react';

import { domainTabs, iconFor, isPlanned, projectNav } from './nav.ts';
import { PROJECTS, type RegistryProject } from './registry.generated.ts';

const project = (over: Partial<RegistryProject> & { id: string; name?: string }): RegistryProject => ({
  name: over.name ?? over.id,
  kind: 'product',
  status: 'active',
  parent: null,
  subprojects: [],
  domains: [],
  opsSurface: false,
  ...over,
}) as RegistryProject;

const domain = (id: string, name = id, summary: string | null = null) => ({ id, name, summary });

describe('projectNav', () => {
  it('reads the real generated registry and keeps the sub-project under its parent', () => {
    const nav = projectNav(PROJECTS);
    assert.equal(nav.length, 10);
    const quill = nav.findIndex((p) => p.id === 'quill');
    const almanac = nav.findIndex((p) => p.id === 'almanac');
    assert.ok(quill >= 0 && almanac >= 0);
    assert.equal(almanac, quill + 1);
    assert.equal(nav[almanac].indented, true);
  });

  it('preserves registry order rather than alphabetical order', () => {
    const nav = projectNav([project({ id: 'zeta' }), project({ id: 'alpha' })]);
    assert.deepEqual(nav.map((p) => p.id), ['zeta', 'alpha']);
  });

  it('renders a child whose parent is missing at top level without throwing', () => {
    const nav = projectNav([project({ id: 'orphan', parent: 'does-not-exist' })]);
    assert.equal(nav.length, 1);
    assert.equal(nav[0].id, 'orphan');
    assert.equal(nav[0].indented, false);
  });

  it('breaks a parent cycle and renders both members at top level', () => {
    const a = project({ id: 'a', parent: 'b' });
    const b = project({ id: 'b', parent: 'a' });
    const nav = projectNav([a, b]);
    assert.deepEqual(nav.map((p) => p.id), ['a', 'b']);
    assert.ok(nav.every((p) => !p.indented));
  });

  it('returns an empty list for an empty registry', () => {
    assert.deepEqual(projectNav([]), []);
  });
});

describe('domainTabs', () => {
  it('caps 12 domains at 8 plus an overflow entry of 4', () => {
    const p = project({ id: 'big', domains: Array.from({ length: 12 }, (_, i) => domain(`d${i}`)) });
    const tabs = domainTabs([p], 'big');
    assert.equal(tabs[0].kind, 'overview');
    assert.equal(tabs.filter((t) => t.kind === 'domain').length, 8);
    const overflow = tabs.find((t) => t.kind === 'overflow');
    assert.ok(overflow);
    assert.equal(overflow!.overflowCount, 4);
  });

  it('returns the Overview tab alone for a project with no domains', () => {
    const tabs = domainTabs([project({ id: 'empty' })], 'empty');
    assert.equal(tabs.length, 1);
    assert.equal(tabs[0].kind, 'overview');
  });
});

describe('iconFor / isPlanned', () => {
  it('maps a known id to its hand-mapped icon', () => {
    assert.equal(iconFor('harbor'), Building2);
  });

  it('returns the documented fallback for an unknown id', () => {
    assert.equal(iconFor('brand-new-project'), FolderKanban);
  });

  it('marks only planned projects as planned', () => {
    assert.equal(isPlanned(project({ id: 'anvil', status: 'planned' })), true);
    assert.equal(isPlanned(project({ id: 'beacon', status: 'active' })), false);
  });
});
