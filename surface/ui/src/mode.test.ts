// Node's own test runner, no framework: `node --test src/mode.test.ts`.
//
// JSX-free and React-free so it runs under Node's type stripping with no build step.
// The import carries the `.ts` extension because Node resolves what is on disk, not what
// tsc would emit.
import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import { modeForRoute, modeLabel, type ModeContext } from './mode.ts';

const ctx = (runners: Record<string, boolean> = {}): ModeContext => ({
  projectHasRunner: (id: string) => runners[id] ?? false,
});

describe('modeForRoute', () => {
  it('marks the Team landing page live', () => {
    assert.equal(modeForRoute('/', ctx()), 'live');
  });

  it('marks the Team control-plane pages live', () => {
    for (const path of ['/runs', '/work', '/roster', '/reviews']) {
      assert.equal(modeForRoute(path, ctx()), 'live', path);
    }
  });

  it('marks a project with a runner live', () => {
    assert.equal(modeForRoute('/projects/harbor', ctx({ harbor: true })), 'live');
  });

  it('marks a runner-less project unknown', () => {
    assert.equal(modeForRoute('/projects/anvil', ctx({ anvil: false })), 'unknown');
  });

  it('marks an unknown project id unknown', () => {
    assert.equal(modeForRoute('/projects/unknown-id', ctx()), 'unknown');
  });

  it('marks a work item live', () => {
    assert.equal(modeForRoute('/projects/p/work/t_001', ctx()), 'live');
  });

  it('marks an unmatched route unknown', () => {
    assert.equal(modeForRoute('/some-future-route', ctx()), 'unknown');
  });

  it('renders no badge for unknown', () => {
    assert.equal(modeLabel('unknown'), null);
  });

  it('renders the live label in the red tone with the word commit', () => {
    const label = modeLabel('live');
    assert.ok(label);
    assert.equal(label.tone, 'red');
    assert.match(label.label, /commit/);
  });

  it('handles the empty and root paths without throwing', () => {
    assert.equal(modeForRoute('', ctx()), 'live');
    assert.equal(modeForRoute('/', ctx()), 'live');
  });
});
