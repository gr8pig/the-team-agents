// Node's own test runner, no framework and no JSX: `node --test`.
// JSX-free on purpose; `import type` for the team-api shapes is erased at
// runtime so this file never pulls the query client into the test process.
import assert from 'node:assert/strict';
import { describe, it } from 'node:test';

import type { ArtefactSlot, WorkItemDetail } from '../../team-api';
import {
  bandState,
  consistencyFlags,
  durationPressure,
  flowSteps,
  missingReason,
  policyForRisk,
  severityGroups,
  testJoin,
  type Finding,
} from './bands.ts';

const slot = (data: Record<string, unknown> | null = {}, present = true, parsed = true): ArtefactSlot => ({
  present,
  parsed,
  data,
  error: null,
  truncated: false,
  byte_cap: 262144,
});

const missing = (file: string): ArtefactSlot => ({
  present: false,
  parsed: false,
  data: null,
  error: `no ${file} in the run directory`,
  truncated: false,
  byte_cap: 262144,
});

function detail(over: Partial<WorkItemDetail> = {}): WorkItemDetail {
  return {
    project: 'fake',
    task_id: 't_001',
    run_dir: '/srv/ai-runners/fake/runs/t_001',
    brief: slot(),
    state: slot(),
    postcheck: slot(),
    result: slot(),
    review: slot(),
    ...over,
  };
}

const flow = (risk: 'low' | 'medium' | 'high') => policyForRisk(risk)!.flow;
const state = (steps: ReturnType<typeof flowSteps>, name: string) => steps.find((s) => s.name === name)!.state;

describe('flowSteps', () => {
  it('1 — medium success marks the evidence-backed steps done, ci and human_merge not reached', () => {
    const item = detail({
      result: slot({ status: 'success', tests: [{ command: 'make test', exit_code: 0 }], pr_url: 'https://github.com/x/pull/1' }),
      review: slot({ verdict: 'approve' }),
    });
    const steps = flowSteps(flow('medium'), item);
    assert.deepEqual(
      steps.map((s) => [s.name, s.state]),
      [
        ['agent', 'done'],
        ['tests', 'done'],
        ['second_model_review', 'done'],
        ['pull_request', 'done'],
        ['ci', 'not reached'],
        ['human_merge', 'not reached'],
      ],
    );
    assert.equal(steps.find((s) => s.name === 'human_merge')!.humanRequired, true);
  });

  it('2 — one failing test fails the tests step and leaves later steps not reached', () => {
    const item = detail({ result: slot({ status: 'success', tests: [{ command: 'make test', exit_code: 1 }] }) });
    const steps = flowSteps(flow('medium'), item);
    assert.equal(state(steps, 'tests'), 'failed');
    for (const name of ['second_model_review', 'pull_request', 'ci', 'human_merge']) {
      assert.equal(state(steps, name), 'not reached');
    }
  });

  it('3 — a request_changes verdict fails the review step', () => {
    const item = detail({
      result: slot({ status: 'success', tests: [{ command: 'make test', exit_code: 0 }] }),
      review: slot({ verdict: 'request_changes' }),
    });
    assert.equal(state(flowSteps(flow('medium'), item), 'second_model_review'), 'failed');
  });

  it('4 — a missing review.json is not reached, never optimistically done', () => {
    const item = detail({
      result: slot({ status: 'success', tests: [{ command: 'make test', exit_code: 0 }] }),
      review: missing('review.json'),
    });
    assert.equal(state(flowSteps(flow('medium'), item), 'second_model_review'), 'not reached');
  });

  it('5 — a high-risk flow with nothing run is ten not-reached steps, human_approves_plan flagged', () => {
    const item = detail({ result: missing('result.json'), review: missing('review.json') });
    const steps = flowSteps(flow('high'), item);
    assert.equal(steps.length, 10);
    assert.ok(steps.every((s) => s.state !== 'done' && s.state !== 'failed'));
    const planApproval = steps.find((s) => s.name === 'human_approves_plan')!;
    assert.equal(planApproval.state, 'not reached');
    assert.equal(planApproval.humanRequired, true);
  });

  it('15 — an unknown step name renders not reached with the no-artefact reason, never a crash', () => {
    const steps = flowSteps(['something_unfamiliar'], detail());
    assert.equal(steps.length, 1);
    assert.equal(steps[0].state, 'not reached');
    assert.equal(steps[0].tooltip, 'the surface has no artefact for this step');
  });

  it('16 — an empty policy flow yields an empty stepper without throwing', () => {
    assert.deepEqual(flowSteps([], detail()), []);
  });
});

describe('testJoin', () => {
  it('6 — two demanded, one reported passing: one passed and one not run', () => {
    assert.deepEqual(testJoin(['a', 'b'], [{ command: 'a', exit_code: 0 }]), [
      { command: 'a', state: 'passed' },
      { command: 'b', state: 'not run' },
    ]);
  });

  it('7 — one demanded, two reported: one passed and one not demanded', () => {
    assert.deepEqual(
      testJoin(['a'], [
        { command: 'a', exit_code: 0 },
        { command: 'b', exit_code: 0 },
      ]),
      [
        { command: 'a', state: 'passed' },
        { command: 'b', state: 'not demanded' },
      ],
    );
  });

  it('8 — nothing demanded, nothing reported: an empty array, no throw', () => {
    assert.deepEqual(testJoin([], []), []);
  });

  it('9 — the same command demanded twice keeps both rows, no dedupe', () => {
    assert.equal(testJoin(['a', 'a'], [{ command: 'a', exit_code: 0 }]).length, 2);
  });
});

describe('bandState / missingReason', () => {
  it('10 — an absent artefact is missing and the reason names the file', () => {
    const absent = missing('result.json');
    assert.equal(bandState(absent), 'missing');
    assert.match(missingReason(absent, 'result.json'), /result\.json/);
  });

  it('11 — a present-but-unparsable artefact is unparsable, distinct from missing', () => {
    const unparsable: ArtefactSlot = {
      present: true,
      parsed: false,
      data: null,
      error: 'result.json is not valid JSON',
      truncated: false,
      byte_cap: 262144,
    };
    assert.equal(bandState(unparsable), 'unparsable');
    assert.notEqual(bandState(unparsable), bandState(missing('result.json')));
  });
});

describe('severityGroups / durationPressure', () => {
  it('12 — nit-only findings leave the other severities as empty arrays, never undefined', () => {
    const findings: Finding[] = [{ severity: 'nit', file: 'a.ts', line: 1, title: 't', detail: 'd' }];
    const groups = severityGroups(findings);
    assert.deepEqual(groups.blocking, []);
    assert.deepEqual(groups.major, []);
    assert.deepEqual(groups.minor, []);
    assert.equal(groups.nit.length, 1);
  });

  it('13 — 400 s against a 5-minute cap is over', () => {
    assert.equal(durationPressure(400, 5), 'over');
  });

  it('14 — a null duration or cap is unknown, not a guess', () => {
    assert.equal(durationPressure(null, 5), 'unknown');
    assert.equal(durationPressure(400, null), 'unknown');
  });
});

describe('policyForRisk', () => {
  it('resolves the three risk classes and never defaults unknown risk to low', () => {
    assert.equal(policyForRisk('low')!.flow.length, 6);
    assert.equal(policyForRisk('medium')!.flow.length, 6);
    assert.equal(policyForRisk('high')!.flow.length, 10);
    assert.equal(policyForRisk('high')!.security_review_required, true);
    assert.equal(policyForRisk('low')!.human_required, false);
    assert.equal(policyForRisk(null), null);
    assert.equal(policyForRisk('unknown'), null);
  });
});

describe('consistencyFlags', () => {
  it('flags success with nothing committed', () => {
    const item = detail({
      result: slot({ status: 'success', tests: [], warnings: [], needs_human: false }),
      postcheck: slot({ committed_by_agent_job: false }),
    });
    assert.equal(consistencyFlags(item).result_success_but_nothing_committed, true);
  });

  it('flags a review of a different commit than the run produced', () => {
    const item = detail({
      result: slot({ status: 'success', commit: 'aaa', tests: [], warnings: [], needs_human: false }),
      review: slot({ reviewed_commit: 'bbb', verdict: 'approve', findings: [] }),
    });
    assert.equal(consistencyFlags(item).review_stale, true);
  });

  it('names the demanded-but-not-run test commands', () => {
    const item = detail({
      brief: slot({ test_commands: ['x', 'y'] }),
      result: slot({ status: 'success', tests: [{ command: 'x', exit_code: 0 }], warnings: [], needs_human: false }),
    });
    assert.deepEqual(consistencyFlags(item).tests_demanded_not_run, ['y']);
  });

  it('flags needs_human with no warning recorded', () => {
    const item = detail({
      result: slot({ status: 'success', tests: [], warnings: [], needs_human: true }),
    });
    assert.equal(consistencyFlags(item).needs_human_without_reason, true);
  });

  it('leaves every flag false for a fully consistent item', () => {
    const item = detail({
      brief: slot({ test_commands: ['x'] }),
      result: slot({ status: 'success', commit: 'aaa', tests: [{ command: 'x', exit_code: 0 }], warnings: ['slow'], needs_human: true }),
      postcheck: slot({ committed_by_agent_job: true }),
      review: slot({ reviewed_commit: 'aaa', verdict: 'approve', findings: [] }),
    });
    assert.deepEqual(consistencyFlags(item), {
      result_success_but_nothing_committed: false,
      review_stale: false,
      tests_demanded_not_run: [],
      needs_human_without_reason: false,
    });
  });
});
