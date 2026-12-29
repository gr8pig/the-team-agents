// Node's own test runner, no framework and no JSX: `node --test`.
// The `.ts` import extension is Node's type-stripping resolving what is on
// disk, not what tsc would emit (the UI's tsconfig allows it with noEmit).
import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import type { DecisionItem } from '../../team-api.ts';
import { countByGroup, domainOptions, EMPTY_FILTERS, filterDecisionItems, kindOptions } from './decisions-filter.ts';

function item(over: Partial<DecisionItem> & { id: string }): DecisionItem {
  return {
    group: 'product',
    kind: 'decision',
    domain: 'ops',
    title: over.id,
    question: `Should we ${over.id}?`,
    blocking: null,
    source: 'docs/x.md:1',
    source_repo: 'harbor',
    answer_shape: 'yes_no',
    ...over,
  };
}

describe('filterDecisionItems', () => {
  it('returns every item when every filter is empty', () => {
    const items = [item({ id: 'a' }), item({ id: 'b' })];
    assert.deepEqual(filterDecisionItems(items, EMPTY_FILTERS), items);
  });

  it('filters by group', () => {
    const items = [item({ id: 'a', group: 'product' }), item({ id: 'b', group: 'platform' })];
    const result = filterDecisionItems(items, { ...EMPTY_FILTERS, group: 'platform' });
    assert.deepEqual(result.map((i) => i.id), ['b']);
  });

  it('unansweredOnly excludes items that carry an answer', () => {
    const items = [
      item({ id: 'a', answer: { answer_id: 'x', ts: 't', choice: 'yes' } }),
      item({ id: 'b', answer: null }),
    ];
    const result = filterDecisionItems(items, { ...EMPTY_FILTERS, unansweredOnly: true });
    assert.deepEqual(result.map((i) => i.id), ['b']);
  });

  it('blockingOnly keeps only blocking === true, excluding both false and null', () => {
    const items = [item({ id: 'a', blocking: true }), item({ id: 'b', blocking: false }), item({ id: 'c', blocking: null })];
    const result = filterDecisionItems(items, { ...EMPTY_FILTERS, blockingOnly: true });
    assert.deepEqual(result.map((i) => i.id), ['a']);
  });

  it('filters by domain and by kind, combined with AND semantics', () => {
    const items = [
      item({ id: 'a', domain: 'ops', kind: 'flag' }),
      item({ id: 'b', domain: 'ops', kind: 'gate' }),
      item({ id: 'c', domain: 'frontend', kind: 'flag' }),
    ];
    const result = filterDecisionItems(items, { ...EMPTY_FILTERS, domain: 'ops', kind: 'flag' });
    assert.deepEqual(result.map((i) => i.id), ['a']);
  });

  it('combines every active filter', () => {
    const items = [
      item({ id: 'a', group: 'product', blocking: true, domain: 'ops', kind: 'flag', answer: null }),
      item({ id: 'b', group: 'product', blocking: true, domain: 'ops', kind: 'flag', answer: { answer_id: 'x', ts: 't', choice: 'no' } }),
      item({ id: 'c', group: 'platform', blocking: true, domain: 'ops', kind: 'flag', answer: null }),
    ];
    const result = filterDecisionItems(items, { group: 'product', unansweredOnly: true, blockingOnly: true, domain: 'ops', kind: 'flag' });
    assert.deepEqual(result.map((i) => i.id), ['a']);
  });
});

describe('countByGroup', () => {
  it('counts items per group id and ignores the current group filter', () => {
    const items = [item({ id: 'a', group: 'product' }), item({ id: 'b', group: 'product' }), item({ id: 'c', group: 'platform' })];
    assert.deepEqual(countByGroup(items), { product: 2, platform: 1 });
  });

  it('returns an empty object for an empty list', () => {
    assert.deepEqual(countByGroup([]), {});
  });
});

describe('domainOptions / kindOptions', () => {
  it('returns distinct values in first-appearance order, not alphabetical', () => {
    const items = [item({ id: 'a', domain: 'ops', kind: 'flag' }), item({ id: 'b', domain: 'adr', kind: 'gate' }), item({ id: 'c', domain: 'ops', kind: 'flag' })];
    assert.deepEqual(domainOptions(items), ['ops', 'adr']);
    assert.deepEqual(kindOptions(items), ['flag', 'gate']);
  });

  it('returns an empty list for an empty register', () => {
    assert.deepEqual(domainOptions([]), []);
    assert.deepEqual(kindOptions([]), []);
  });
});
