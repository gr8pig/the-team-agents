import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import { laneFor, taskBody } from './board-model.ts';

describe('work board evidence', () => {
  it('keeps blocked, failed, and unknown states out of Done', () => {
    assert.equal(laneFor('blocked'), 'attention');
    assert.equal(laneFor('timeout'), 'attention');
    assert.equal(laneFor('running'), 'working');
    assert.equal(laneFor('ready'), 'next');
    assert.equal(laneFor('backlog'), 'proposed');
    assert.equal(laneFor('success'), 'done');
    assert.equal(laneFor('unexpected'), 'other');
    assert.equal(laneFor(null), 'other');
  });
  it('holds successful runs with failed checks, blocked or stale reviews, or missing mandatory review', () => {
    for (const evidence of [{ needs_human: true }, { tests_failed: 1 }, { review_blocking_count: 1 }, { review_verdict: 'request_changes' }, { review_verdict: 'reject' }, { review_stale: true }, { risk: 'medium', has_review: false }, { risk: 'high', has_review: false }]) {
      assert.equal(laneFor('success', { task_id: 't_001', ...evidence }), 'attention');
    }
    assert.equal(laneFor('success', { task_id: 't_001', risk: 'medium', has_review: true, review_verdict: 'approve' }), 'done');
    assert.equal(laneFor('running', { task_id: 't_001', risk: 'medium', has_review: false }), 'working');
  });
  it('recognises native Hermes triage, todo, scheduled, and archived task states', () => {
    assert.equal(laneFor('triage'), 'proposed');
    assert.equal(laneFor('todo'), 'next');
    assert.equal(laneFor('scheduled'), 'next');
    assert.equal(laneFor('archived'), 'archived');
    assert.equal(laneFor('cancelled'), 'archived');
  });
  it('reads the actual structured objective and criteria without exposing the JSON as prose', () => {
    const brief = taskBody('Intro\n```json\n{"objective":"Fix the navigation","acceptance":["Keyboard works",null,4]}\n```');
    assert.deepEqual(brief, { objective: 'Fix the navigation', acceptance: ['Keyboard works'] });
    assert.deepEqual(taskBody('A plain instruction'), { objective: 'A plain instruction', acceptance: [] });
    assert.deepEqual(taskBody(null), { objective: '', acceptance: [] });
    const malformed = '```json\n{broken}\n```';
    assert.equal(taskBody(malformed).objective, malformed);
  });
});
