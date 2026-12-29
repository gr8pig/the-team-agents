// Node's own test runner, no framework and no JSX: `node --test`.
//
// The import carries the `.ts` extension because Node's type stripping resolves
// what is on disk, not what tsc would emit (the UI tsconfig allows it with noEmit).
import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import {
  attributionLabel,
  domainCounts,
  itemsInDomain,
  kindGroupId,
  kindGroups,
  tabsFor,
  unassigned,
  type DomainCarrier,
  type ProjectTabsLike,
} from './attribution.ts';

const domain = (id: string, name = id) => ({ id, name });

function projectWith(ids: string[]): ProjectTabsLike {
  return { domains: ids.map((id) => domain(id)) };
}

describe('tabsFor', () => {
  it('a project with 3 domains yields Overview + 3 domain tabs + the three trailing tabs', () => {
    const tabs = tabsFor(projectWith(['a', 'b', 'c']));
    assert.deepEqual(tabs.map((t) => t.kind), ['overview', 'domain', 'domain', 'domain', 'section', 'section', 'section']);
    assert.deepEqual(tabs.filter((t) => t.kind === 'domain').map((t) => t.domainId), ['a', 'b', 'c']);
  });

  it('a project with 0 domains yields Overview and the trailing sections only', () => {
    const tabs = tabsFor(projectWith([]));
    assert.deepEqual(tabs.map((t) => t.id), ['overview', 'work', 'runs', 'memory']);
  });

  it('a null project (degraded) yields Overview alone and never throws', () => {
    const tabs = tabsFor(null);
    assert.deepEqual(tabs.map((t) => t.id), ['overview']);
  });

  it('12 domains cap at 8 plus an overflow entry of 4', () => {
    const tabs = tabsFor(projectWith(Array.from({ length: 12 }, (_, i) => `d${i + 1}`)));
    const domainTabs = tabs.filter((t) => t.kind === 'domain');
    assert.equal(domainTabs.length, 9);
    assert.equal(domainTabs[8].label, '+4');
  });
});

describe('itemsInDomain / unassigned', () => {
  const carrier = (domainRef: DomainCarrier['domain']): DomainCarrier => ({ domain: domainRef });

  it('itemsInDomain returns only the matching id, regardless of source', () => {
    const items = [
      carrier({ id: 'a', source: 'declared' }),
      carrier({ id: 'b', source: 'paths' }),
      carrier({ id: 'a', source: 'labels' }),
      carrier(null),
    ];
    const matched = itemsInDomain(items, 'a');
    assert.equal(matched.length, 2);
    assert.ok(matched.every((i) => i.domain?.id === 'a'));
  });

  it('unassigned counts both domain:null and a missing domain', () => {
    const items: DomainCarrier[] = [{ domain: null }, {}, { domain: { id: 'a', source: 'declared' } }];
    assert.equal(unassigned(items).length, 2);
  });
});

describe('attributionLabel', () => {
  it('path-derived attribution carries the files-changed wording', () => {
    const from = 'files changed';
    assert.equal(attributionLabel({ id: 'ontology', source: 'paths' }), `ontology · from ${from}`);
  });

  it('declared attribution is the id alone, no parenthetical', () => {
    assert.equal(attributionLabel({ id: 'ontology', source: 'declared' }), 'ontology');
  });

  it('null attribution is null so the caller renders nothing', () => {
    assert.equal(attributionLabel(null), null);
  });
});

describe('domainCounts', () => {
  it('a null rollup reads as null, not 0', () => {
    const counts = domainCounts({ domains: [domain('a')], tasks: null, runs: null });
    assert.equal(counts.a.open, null);
    assert.equal(counts.a.recent, null);
    assert.equal(counts.a.tasks, null);
  });

  it('a domain id containing regex metacharacters is handled as a plain string', () => {
    const counts = domainCounts({
      domains: [domain('a.b+c?')],
      tasks: [{ domain: { id: 'a.b+c?', source: 'declared' }, status: 'running' }],
      runs: [{ domain: { id: 'a.b+c?', source: 'paths' }, status: 'failed' }],
    });
    assert.equal(counts['a.b+c?'].running, 1);
    assert.equal(counts['a.b+c?'].failed, 1);
  });
});

describe('index grouping', () => {
  it('an unrecognised kind lands in Other and is never dropped', () => {
    assert.equal(kindGroupId('something-new'), 'other');
    assert.equal(kindGroups([{ kind: 'product' }, { kind: 'something-new' }]).at(-1)?.kind, 'other');
  });

  it('orders product, research-programme, studio, then other', () => {
    const groups = kindGroups([{ kind: 'research-programme' }, { kind: 'product' }, { kind: 'zzz' }]);
    assert.deepEqual(groups.map((g) => g.kind), ['product', 'research-programme', 'other']);
  });
});
