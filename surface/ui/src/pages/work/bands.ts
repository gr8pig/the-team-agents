// Derivation for the work-item view. JSX-free on purpose:
// the page renders, this file decides. Every rule reads the run
// artefacts (task.json / state.json / postcheck.json / result.json /
// review.json) and the literal risk flows from policies/policy.yaml — it
// never composes a sentence about what an agent was trying to do.

import type { ArtefactSlot, WorkItemDetail, RunUsage, RunCost, RunBudget } from '../../team-api';

export type Severity = 'blocking' | 'major' | 'minor' | 'nit';
// Four stepper states are declared, but `waiting on you` is never emitted: the
// tests pin every `human_*` step to `not reached` with a separate `humanRequired` flag, so "needs a human" is
// a distinct badge on a not-reached step rather than a fifth derivation rule.
export type FlowStepState = 'done' | 'failed' | 'not reached' | 'waiting on you';
export type TestRowState = 'passed' | 'failed' | 'not run' | 'not demanded';
export type Pressure = 'ok' | 'near' | 'over' | 'unknown';

export interface TestResult {
  command: string;
  exit_code: number | string;
}

export interface Finding {
  severity: Severity;
  file: string;
  line: number | null;
  title: string;
  detail: string;
}

export interface FlowStep {
  name: string;
  state: FlowStepState;
  /** True for a step the flow names as a human action (e.g. `human_merge`). */
  humanRequired: boolean;
  tooltip: string | null;
}

export interface TestRow {
  command: string;
  state: TestRowState;
}

export interface ConsistencyFlags {
  result_success_but_nothing_committed: boolean;
  review_stale: boolean;
  tests_demanded_not_run: string[];
  needs_human_without_reason: boolean;
}

// ---- typed artefact shapes, all read defensively -------------------------

export interface BriefData {
  task_id?: string;
  project?: string;
  title?: string;
  objective?: string;
  acceptance?: string[];
  test_commands?: string[];
  risk?: string;
  worker?: string;
  engine?: string;
  reviewer?: string;
  max_runtime_minutes?: number;
  scope?: { allowed_paths?: string[]; forbidden_paths?: string[] };
  memory?: { bank_id?: string; recall?: boolean; retain_mode?: string };
}

export interface StateData {
  state?: string;
  engine?: string;
  exit_code?: number | string;
  started_at?: string;
  finished_at?: string;
}

export interface PostcheckData {
  /** The runner's own check, not the engine's claim (collectors returns it verbatim). */
  committed_by_agent_job?: boolean;
  committed?: boolean;
  base_sha?: string;
  head_sha?: string;
  porcelain_clean?: boolean;
  dirty?: string[];
}

export interface ResultData {
  usage?: RunUsage | null;
  cost?: RunCost | null;
  budget?: RunBudget | null;
  task_id?: string;
  project?: string;
  engine?: string;
  status?: string;
  summary?: string;
  branch?: string;
  commit?: string;
  files_changed?: string[];
  tests?: TestResult[];
  warnings?: string[];
  needs_human?: boolean;
  started_at?: string;
  finished_at?: string;
  duration_s?: number;
  log_path?: string;
  worktree?: string;
  pr_url?: string | null;
  memory_retained?: boolean;
}

export interface ReviewData {
  task_id?: string;
  reviewed_commit?: string;
  reviewer?: string;
  verdict?: string;
  findings?: Finding[];
  summary?: string;
  created_at?: string;
}

function slotData<T>(slot: ArtefactSlot | null | undefined): T | null {
  if (slot && slot.parsed && typeof slot.data === 'object' && slot.data != null) return slot.data as T;
  return null;
}

export const briefOf = (item: WorkItemDetail | null): BriefData | null => slotData<BriefData>(item?.brief);
export const stateOf = (item: WorkItemDetail | null): StateData | null => slotData<StateData>(item?.state);
export const postcheckOf = (item: WorkItemDetail | null): PostcheckData | null => slotData<PostcheckData>(item?.postcheck);
export const resultOf = (item: WorkItemDetail | null): ResultData | null => slotData<ResultData>(item?.result);
export const reviewOf = (item: WorkItemDetail | null): ReviewData | null => slotData<ReviewData>(item?.review);

const exitIsZero = (code: number | string | null | undefined): boolean => code === 0 || code === '0';

// ---- the PLAN flow (literal risk flows from policies/policy.yaml) --------

export interface PolicyClass {
  flow: string[];
  human_required: boolean;
  second_model_required: boolean;
  security_review_required: boolean;
  concurrency_limit: number | null;
}

const POLICY_CLASSES: Record<'low' | 'medium' | 'high', PolicyClass> = {
  low: {
    flow: ['agent', 'tests', 'automated_review', 'pull_request', 'ci', 'merge'],
    human_required: false,
    second_model_required: false,
    security_review_required: false,
    concurrency_limit: 2,
  },
  medium: {
    flow: ['agent', 'tests', 'second_model_review', 'pull_request', 'ci', 'human_merge'],
    human_required: true,
    second_model_required: true,
    security_review_required: false,
    concurrency_limit: 2,
  },
  high: {
    flow: [
      'agent_plan',
      'human_approves_plan',
      'implementation_worktree',
      'tests',
      'second_model_security_review',
      'pull_request',
      'ci_and_security_checks',
      'human_code_review',
      'staging',
      'human_production_approval',
    ],
    human_required: true,
    second_model_required: true,
    security_review_required: true,
    concurrency_limit: 1,
  },
};

/** The risk class resolved against the policy literals. Unknown risk is null, never low. */
export function policyForRisk(risk: string | null | undefined): PolicyClass | null {
  if (risk === 'low' || risk === 'medium' || risk === 'high') return POLICY_CLASSES[risk];
  return null;
}

// ---- 1. flowSteps --------------------------------------------------------

export function flowSteps(policyFlow: string[], item: WorkItemDetail): FlowStep[] {
  const result = resultOf(item);
  const review = reviewOf(item);
  const resultPresent = item.result?.present === true && item.result?.parsed === true;
  const reviewPresent = item.review?.present === true && item.review?.parsed === true;
  const tests = result?.tests ?? [];
  const resultStatus = result?.status;

  let blocked = false;
  return policyFlow.map((name): FlowStep => {
    const key = name.toLowerCase();
    if (blocked) {
      return { name, state: 'not reached', humanRequired: false, tooltip: 'not reached: an earlier step failed' };
    }
    // Human steps are never marked done from artefacts; they are a not-reached
    // step that the surface flags as needing a human.
    if (key.includes('human')) {
      return { name, state: 'not reached', humanRequired: true, tooltip: null };
    }
    if (key.includes('ci')) {
      return { name, state: 'not reached', humanRequired: false, tooltip: 'the surface has no artefact for this step' };
    }
    if (key.includes('agent')) {
      if (!resultPresent) return { name, state: 'not reached', humanRequired: false, tooltip: null };
      const failed = resultStatus === 'failed' || resultStatus === 'timeout' || resultStatus === 'rejected';
      if (failed) blocked = true;
      return { name, state: failed ? 'failed' : 'done', humanRequired: false, tooltip: null };
    }
    if (key.includes('tests')) {
      if (tests.length === 0) return { name, state: 'not reached', humanRequired: false, tooltip: null };
      const failed = tests.some((t) => !exitIsZero(t.exit_code));
      if (failed) blocked = true;
      return { name, state: failed ? 'failed' : 'done', humanRequired: false, tooltip: null };
    }
    if (key.includes('review')) {
      if (!reviewPresent) return { name, state: 'not reached', humanRequired: false, tooltip: null };
      const verdict = review?.verdict;
      if (verdict === 'approve') return { name, state: 'done', humanRequired: false, tooltip: null };
      if (verdict === 'request_changes' || verdict === 'reject') {
        blocked = true;
        return { name, state: 'failed', humanRequired: false, tooltip: null };
      }
      return { name, state: 'not reached', humanRequired: false, tooltip: null };
    }
    if (key.includes('pull_request')) {
      return result?.pr_url
        ? { name, state: 'done', humanRequired: false, tooltip: null }
        : { name, state: 'not reached', humanRequired: false, tooltip: null };
    }
    return { name, state: 'not reached', humanRequired: false, tooltip: 'the surface has no artefact for this step' };
  });
}

// ---- 2. testJoin ---------------------------------------------------------

export function testJoin(demanded: string[], reported: TestResult[]): TestRow[] {
  const remaining = new Map<string, TestResult[]>();
  for (const r of reported) {
    const list = remaining.get(r.command) ?? [];
    list.push(r);
    remaining.set(r.command, list);
  }

  const rows: TestRow[] = [];
  for (const command of demanded) {
    const matches = remaining.get(command);
    const match = matches && matches.length > 0 ? matches.shift()! : undefined;
    rows.push({
      command,
      state: match ? (exitIsZero(match.exit_code) ? 'passed' : 'failed') : 'not run',
    });
  }
  // Anything the engine reported that was never demanded is surfaced, not dropped.
  for (const [command, list] of remaining) {
    for (const _ of list) rows.push({ command, state: 'not demanded' });
  }
  return rows;
}

// ---- 3. artefact slot state ---------------------------------------------

export function bandState(slot: ArtefactSlot | null | undefined): 'ok' | 'missing' | 'unparsable' {
  if (!slot?.present) return 'missing';
  if (!slot.parsed) return 'unparsable';
  return 'ok';
}

export function missingReason(slot: ArtefactSlot | null | undefined, file: string): string {
  if (!slot?.present) return `no ${file} in the run directory`;
  if (!slot.parsed) return slot.error || `${file} could not be parsed`;
  return slot.error || '';
}

// ---- 4. severityGroups ---------------------------------------------------

export function severityGroups(findings: Finding[]): Record<Severity, Finding[]> {
  const groups: Record<Severity, Finding[]> = { blocking: [], major: [], minor: [], nit: [] };
  for (const finding of findings) {
    const bucket = groups[finding.severity];
    if (bucket) bucket.push(finding);
  }
  return groups;
}

// ---- 5. durationPressure -------------------------------------------------

export function durationPressure(durationS: number | null, capMinutes: number | null): Pressure {
  if (durationS == null || capMinutes == null) return 'unknown';
  const capS = capMinutes * 60;
  if (durationS > capS) return 'over';
  if (durationS > capS * 0.8) return 'near';
  return 'ok';
}

// ---- the four consistency flags -----------------------------------------
// The DISJOINT API ships the five artefacts but not a computed `consistency`
// object, so these four contradictions are derived here from the artefacts
// the payload already carries. They are computed, never resolved.

export function consistencyFlags(item: WorkItemDetail): ConsistencyFlags {
  const result = resultOf(item);
  const postcheck = postcheckOf(item);
  const review = reviewOf(item);
  const brief = briefOf(item);

  const committed = postcheck?.committed_by_agent_job ?? postcheck?.committed;
  const result_success_but_nothing_committed = result?.status === 'success' && committed === false;
  const review_stale = Boolean(review?.reviewed_commit) && Boolean(result?.commit) && review!.reviewed_commit !== result!.commit;
  const tests_demanded_not_run = testJoin(brief?.test_commands ?? [], result?.tests ?? [])
    .filter((row) => row.state === 'not run')
    .map((row) => row.command);
  const needs_human_without_reason = result?.needs_human === true && (result?.warnings ?? []).length === 0;

  return {
    result_success_but_nothing_committed,
    review_stale,
    tests_demanded_not_run,
    needs_human_without_reason,
  };
}
