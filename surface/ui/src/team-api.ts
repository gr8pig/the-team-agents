// Data access for the Team surface.
//
// Every helper here talks to `/api/team/*`, which the web server in front of the
// dashboard proxies over a unix socket to `the-team-api` (surface/api/team_api.py);
// in local development the Vite proxy does the same. The service is fail-soft by contract: a broken collector
// answers HTTP 200 with `{"ok":false,"error":"…"}` inside that section and a
// top-level `degraded:true`, and never 500s the whole page.
//
// So this client never throws. A non-200, a `degraded` payload, a section that
// reports `ok:false`, or a dead socket all resolve to the same envelope —
// `{data, degraded, error, status, fetchedAt}` — and each card on screen
// decides for itself whether it has something to draw. `section()` splits a
// per-collector section out of an envelope so one dead source degrades one
// card, not the page.
import { useQuery } from '@tanstack/react-query';

const TEAM = '/api/team';
const STALE_MS = 30_000;
/** The run log follows a running job; the page owns the toggle, the hook the cadence. */
export const LOG_REFRESH_MS = 5_000;

/** The result shape of every Team call. Nothing here is ever thrown. */
export interface TeamEnvelope<T> {
  data: T | null;
  degraded: boolean;
  error: string | null;
  status: number | null;
  fetchedAt: number;
}

/** The part of an envelope a card needs to say "this bit is degraded". */
export interface TeamStatus {
  degraded: boolean;
  error: string | null;
}

/** "Nothing to report": the status of a call that has not answered yet. */
export const OK_STATUS: TeamStatus = { degraded: false, error: null };

/** One collector's section of a fail-soft response, split out for one card. */
export interface SectionState<T> {
  ok: boolean;
  data: T | null;
  error: string | null;
}

function message(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

async function call<T>(path: string, init?: RequestInit): Promise<TeamEnvelope<T>> {
  const url = `${TEAM}${path}`;
  const fetchedAt = Date.now();
  try {
    const res = await fetch(url, { headers: { Accept: 'application/json' }, ...init });
    const text = await res.text();
    let parsed: unknown = null;
    try {
      parsed = text ? JSON.parse(text) : null;
    } catch {
      // A proxy that answers HTML (a stale container, a Caddy 404 page) is a
      // degraded answer, not a thrown one — say so and keep the text short.
      return {
        data: null,
        degraded: true,
        error: `not JSON (${res.status} ${res.statusText || 'no status text'})`,
        status: res.status,
        fetchedAt,
      };
    }
    const body = parsed && typeof parsed === 'object' ? (parsed as Record<string, unknown>) : null;
    const reported = typeof body?.error === 'string' ? body.error : null;
    if (!res.ok) {
      return {
        data: (parsed as T | null) ?? null,
        degraded: true,
        error: reported ?? `${res.status} ${res.statusText || 'error'}`,
        status: res.status,
        fetchedAt,
      };
    }
    return {
      data: (parsed as T | null) ?? null,
      degraded: body?.degraded === true,
      error: reported,
      status: res.status,
      fetchedAt,
    };
  } catch (e) {
    // The socket is unreachable (container restarting, Caddy not yet
    // reloaded for /api/team). Same envelope: this is data, not an exception.
    return { data: null, degraded: true, error: message(e), status: null, fetchedAt };
  }
}

/**
 * Split one named collector out of a response. Absent, null and
 * `{"ok":false,"error":…}` all read as "this section has nothing for you",
 * which is exactly what one degraded card should render.
 */
export function section<T extends object>(value: T | null | undefined): SectionState<T> {
  if (value == null || typeof value !== 'object') return { ok: false, data: null, error: null };
  const raw = value as Record<string, unknown>;
  if (raw.ok === false) {
    return { ok: false, data: value, error: typeof raw.error === 'string' ? raw.error : 'collector failed' };
  }
  return { ok: true, data: value, error: null };
}

/** A card's own status: its section failed, or the envelope could not answer at all. */
export function sectionStatus<T extends object>(state: SectionState<T>, envelope?: TeamStatus): TeamStatus {
  if (state.ok) return { degraded: false, error: null };
  return { degraded: true, error: state.error ?? envelope?.error ?? 'no data from this collector' };
}

export const envelopeStatus = (envelope: TeamEnvelope<unknown>): TeamStatus => ({ degraded: envelope.degraded, error: envelope.error });

// ---- Payload shapes -------------------------------------------------------
// Every field is optional and read defensively: the collectors are fail-soft,
// so a given run of the API can return a partly-filled object, and a card that
// cannot format a value must say "—" rather than render `undefined`.

export interface HostStats {
  load1?: number | null;
  load5?: number | null;
  load15?: number | null;
  cpu_count?: number | null;
  cpu_percent?: number | null;
  mem_total_bytes?: number | null;
  mem_used_bytes?: number | null;
  mem_available_bytes?: number | null;
  mem_total?: number | null;
  mem_used?: number | null;
  disk_total_bytes?: number | null;
  disk_used_bytes?: number | null;
  disk_free_bytes?: number | null;
  disk_mount?: string | null;
}

export interface ContainerInfo {
  name: string;
  status?: string | null;
  state?: string | null;
  image?: string | null;
  health?: string | null;
  uptime?: string | null;
}

export interface WalletInfo {
  available?: number | null;
  balance?: number | null;
  currency?: string | null;
  fetched_at?: string | null;
}

export interface OverviewCounts {
  profiles?: number | null;
  tasks_open?: number | null;
  tasks_running?: number | null;
  tasks_blocked?: number | null;
  runs_failed_24h?: number | null;
  gates_open?: number | null;
}

export interface HindsightStatus {
  status?: string | null;
  version?: string | null;
  facts_total?: number | null;
  banks?: number | null;
}

export interface TeamOverview {
  host?: HostStats | null;
  containers?: ContainerInfo[] | null;
  /** The wallet collector is the flakiest one (an outbound HTTPS call), so it is its own section. */
  wallets?: { deepseek?: WalletInfo | null } | null;
  counts?: OverviewCounts | null;
  hindsight?: HindsightStatus | null;
  degraded?: boolean;
  error?: string | null;
}

export interface TeamProfile {
  name: string;
  description?: string | null;
  bank?: string | null;
  gateway_running?: boolean | null;
}

/** One queue item. The collector returns only the id/engine/timestamp — never the contract body. */
export interface QueueItem {
  file?: string | null;
  task_id?: string | null;
  engine?: string | null;
  queued_at?: string | null;
  state?: string | null;
  reason?: string | null;
  next_eligible_at?: string | null;
  schedule?: TaskSchedule | null;
}

/** The read-only execution queue snapshot for one project. */
export interface TeamQueue {
  deferred?: number | null;
  blocked?: number | null;
  pending?: number | null;
  running?: number | null;
  done?: number | null;
  failed?: number | null;
  oldest_pending_age_s?: number | null;
  items?: QueueItem[] | null;
}

/** Per-project concurrency read from policy.yaml; null when the policy is unreadable. */
export interface TeamConcurrency {
  limit?: number | null;
  in_flight?: number | null;
  source?: string | null;
}

/** The `GET /queue` row, folded into the roster payload as `runners[]` too. */
export interface TeamQueueProject {
  project?: string | null;
  service?: string | null;
  service_state?: string | null;
  queue?: TeamQueue | null;
  queue_alert?: boolean | null;
  concurrency?: TeamConcurrency | null;
  worktrees?: { count?: number | null; paths?: string[] | null } | null;
}

export interface TeamQueuePayload {
  projects?: TeamQueueProject[] | null;
  degraded?: boolean;
  error?: string | null;
}

export interface TeamRunner {
  user: string;
  project?: string | null;
  home?: string | null;
  repo_present?: boolean | null;
  engine_claude?: string | null;
  engine_codex?: string | null;
  service?: string | null;
  service_state?: string | null;
  queue_pending?: number | null;
  queue?: TeamQueue | null;
  queue_alert?: boolean | null;
  concurrency?: TeamConcurrency | null;
  worktrees?: { count?: number | null; paths?: string[] | null } | null;
}

export interface TeamRoster {
  profiles?: TeamProfile[] | null;
  runners?: TeamRunner[] | null;
  engines?: { claude_version?: string | null; codex_version?: string | null } | null;
  degraded?: boolean;
  error?: string | null;
}

export interface AgentCapabilities {
  ok?: boolean;
  profile?: string;
  platform?: string;
  tools?: { id: string; label: string; enabled: boolean; group: string }[];
  source?: string;
  checked_at?: string;
  runtime_verified?: boolean;
  stale?: boolean;
}

export interface TeamTask {
  id: string;
  board?: string | null;
  title?: string | null;
  body?: string | null;
  status?: string | null;
  assignee?: string | null;
  priority?: string | null;
  branch?: string | null;
  project?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
  last_event?: string | null;
  is_draft?: boolean;
  revision?: number | null;
  controls_supported?: boolean;
  activity?: TaskActivity | null;
  latest_run?: TaskAttempt | null;
  blocked_reason?: string | null;
  /** The API's own attribution: `{ id, source, evidence }` or null. */
  domain?: DomainRef | null;
}

export interface TaskActivity { id: number; kind: string; text?: string | null; actor?: string; created_at?: string | null }
export interface TaskAttempt { id: number; profile?: string | null; status: string; outcome?: string | null; summary?: string | null; error?: string | null; started_at?: string | null; ended_at?: string | null; last_heartbeat_at?: string | null; attempt_count?: number }
export type TaskAction = { action: 'edit'; fields: { title?: string; assignee?: string; priority?: string; objective?: string; acceptance?: string[] } } | { action: 'start'; confirmed: true } | { action: 'hold'; reason: string } | { action: 'archive' };

export interface TeamTasks {
  boards?: string[] | null;
  board?: string | null;
  tasks?: TeamTask[] | null;
  degraded?: boolean;
  error?: string | null;
}

export interface TeamTaskDetail {
  ok?: boolean;
  task?: TeamTask;
  comments?: { id: string; author: string; text: string; created_at?: string }[];
  comments_truncated?: boolean;
  comments_supported?: boolean;
  result?: string | null;
  events?: TaskActivity[];
  runs?: TaskAttempt[];
  start_enabled?: boolean;
}

export interface TeamRun {
  usage?: RunUsage | null;
  cost?: RunCost | null;
  budget?: RunBudget | null;
  task_id: string;
  title?: string | null;
  risk?: string | null;
  review_stale?: boolean | null;
  project?: string | null;
  state?: string | null;
  status?: string | null;
  engine?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
  updated_at?: string | null;
  duration_s?: number | null;
  exit_code?: number | null;
  branch?: string | null;
  commit?: string | null;
  needs_human?: boolean | null;
  /** The API's own attribution: `{ id, source, evidence }` or null. */
  domain?: DomainRef | null;
  files_changed?: number | null;
  files_changed_list?: string[] | null;
  files_changed_paths?: string[] | null;
  tests_total?: number | null;
  tests_failed?: number | null;
  warnings_count?: number | null;
  pr_url?: string | null;
  has_review?: boolean | null;
  review_verdict?: string | null;
  review_blocking_count?: number | null;
  memory_retained?: boolean | null;
  summary?: string | null;
  log_path?: string | null;
  run_dir?: string | null;
}

export interface TeamRuns {
  project?: string | null;
  projects?: string[] | null;
  runs?: TeamRun[] | null;
  degraded?: boolean;
  error?: string | null;
}

/** One row of `GET /work` — the list shape, carried without a kanban join (disjoint id spaces). */
export type WorkItem = TeamRun;

/** The `GET /work` payload: a run list with the join stated as disjoint. */
export interface TeamWork {
  join?: { status?: string | null; note?: string | null } | null;
  project?: string | null;
  status?: string | null;
  items?: WorkItem[] | null;
  total?: number | null;
  limit?: number | null;
  cap?: number | null;
  degraded?: boolean;
  error?: string | null;
}

/** The measured review-coverage number over real run directories. */
export interface ReviewCoverage {
  window_days?: number | null;
  runs_total?: number | null;
  runs_requiring_review?: number | null;
  runs_with_review?: number | null;
  runs_missing_review?: number | null;
  risk_unknown?: number | null;
  ratio?: number | null;
  note?: string | null;
}

/** One row of `GET /reviews` — a run that has a review.json, never graded or softened. */
export interface TeamReview {
  project?: string | null;
  task_id?: string | null;
  verdict?: string | null;
  reviewer?: string | null;
  reviewed_commit?: string | null;
  result_commit?: string | null;
  stale?: boolean | null;
  blocking?: number | null;
  major?: number | null;
  minor?: number | null;
  nit?: number | null;
  summary?: string | null;
  created_at?: string | null;
  href?: string | null;
  schema_violations?: unknown;
}

export interface TeamReviews {
  project?: string | null;
  verdict?: string | null;
  severity?: string | null;
  items?: TeamReview[] | null;
  total?: number | null;
  limit?: number | null;
  cap?: number | null;
  coverage?: ReviewCoverage | null;
  degraded?: boolean;
  error?: string | null;
}

/**
 * One run-directory artefact through the shared four-key envelope
 * (`present` / `parsed` / `data` / `error`). `present` and `parsed` are
 * deliberately separate: "the agent produced nothing" and "the agent produced
 * something unreadable" have different remedies and a human must tell them apart.
 */
export interface ArtefactSlot {
  present: boolean;
  parsed: boolean;
  data: Record<string, unknown> | null;
  error: string | null;
  truncated?: boolean | null;
  byte_cap?: number | null;
}

/**
 * `GET /work/{project}/{task_id}` — `run_detail` plus the disjoint
 * join note. The service may answer a bare `{"ok":false,"error":…}` for an
 * unknown id, so every field here is read defensively.
 */
export interface WorkItemDetail {
  ok?: boolean;
  project?: string | null;
  task_id?: string | null;
  run_dir?: string | null;
  join?: { status?: string | null; note?: string | null } | null;
  brief?: ArtefactSlot | null;
  state?: ArtefactSlot | null;
  postcheck?: ArtefactSlot | null;
  result?: ArtefactSlot | null;
  review?: ArtefactSlot | null;
  budget?: ArtefactSlot | null;
  schema_violations?: Record<string, unknown> | null;
  ts?: string | null;
  error?: string | null;
}

/** The log tail. `lines` is the service's own split; `text` is the fallback. */
export interface TeamRunLog {
  project?: string | null;
  task_id?: string | null;
  stream?: string | null;
  tail?: number | null;
  truncated?: boolean | null;
  bytes?: number | null;
  lines?: string[] | null;
  text?: string | null;
  degraded?: boolean;
  error?: string | null;
}

export interface MemoryBank {
  bank_id: string;
  fact_count?: number | null;
  document_count?: number | null;
  last_document_at?: string | null;
}

export interface TeamMemory {
  banks?: MemoryBank[] | null;
  version?: string | null;
  status?: string | null;
  degraded?: boolean;
  error?: string | null;
}

/**
 * One row of the project registry (`projects.yaml`, served by `/api/team/projects`).
 *
 * The registry file is the single source of truth; every field below can be
 * absent, because the rollups (board counts, run counts, bank facts) are
 * collected independently and a failure sets that one field to `null` while the
 * row itself stands. `degraded_sources` names the ones that failed so a card can
 * say *which* number it could not get rather than drawing a confident zero.
 */
export interface TeamProjectLink {
  name?: string | null;
  url?: string | null;
  note?: string | null;
}

/** One domain facet of a project, as the registry and the API expose it. */
export interface TeamProjectDomain {
  id: string;
  name?: string | null;
  summary?: string | null;
  paths?: string[] | null;
  labels?: string[] | null;
  links?: TeamProjectLink[] | null;
  open_tasks?: number | null;
  running_tasks?: number | null;
  runs_recent?: number | null;
  runs_failed?: number | null;
}

/** The API's per-item attribution, attached to a task or a run. */
export interface DomainRef {
  id: string;
  source: 'declared' | 'paths' | 'labels';
  evidence?: string | null;
}

export interface TeamProjectRepo {
  remote?: string | null;
  default_branch?: string | null;
}

export interface TeamProject {
  id: string;
  name?: string | null;
  tagline?: string | null;
  status?: string | null;
  kind?: string | null;
  /** Set on a sub-project: the id of the project it hangs off. */
  parent?: string | null;
  subprojects?: string[] | null;
  board?: string | null;
  bank?: string | null;
  profile?: string | null;
  runner?: string | null;
  roots?: string[] | null;
  repo?: TeamProjectRepo | null;
  links?: TeamProjectLink[] | null;
  open_tasks?: number | null;
  running_tasks?: number | null;
  runs_recent?: number | null;
  runs_failed?: number | null;
  bank_facts?: number | null;
  /** Names of the rollups that failed for this row (empty = every one answered). */
  degraded_sources?: string[] | null;
  /** The registry's domain facets for this project, in registry order. */
  domains?: TeamProjectDomain[] | null;
  /** Counts of work/runs no rule could attribute to a domain. */
  unassigned?: { tasks?: number | null; runs?: number | null } | null;
  /** `GET /projects/{id}` only: that board's rows and this project's runs. */
  tasks?: TeamTask[] | null;
  runs?: TeamRun[] | null;
  parents?: string[] | null;
  siblings?: string[] | null;
}

export interface TeamProjects {
  version?: number | null;
  /** The registry file's own `updated:` date, when the service passes it through. */
  updated?: string | null;
  projects?: TeamProject[] | null;
  degraded?: boolean;
  error?: string | null;
}

/**
 * `GET /projects/{id}`. The row is documented as the same shape as one `/projects`
 * entry with `tasks`/`runs` added; the service may hand it back bare or wrapped as
 * `{"project": {…}}`, so `projectRow` below accepts either and anything else
 * (notably `{"ok":false,"error":"unknown project"}`) reads as "no row".
 */
export type TeamProjectDetail = TeamProject & { project?: TeamProject | null };

/** One project row out of either shape the detail endpoint can answer with. */
export function projectRow(data: TeamProjectDetail | null | undefined): TeamProject | null {
  if (data == null || typeof data !== 'object') return null;
  if (data.project && typeof data.project === 'object') return data.project;
  return typeof data.id === 'string' && data.id.length > 0 ? data : null;
}

export interface TeamGate {
  id: string;
  gate?: string | null;
  why?: string | null;
  clear_with?: string | null;
  status?: string | null;
}

export interface TeamGates {
  gates?: TeamGate[] | null;
  degraded?: boolean;
  error?: string | null;
}

export interface TeamEvent {
  ts?: string | null;
  level?: string | null;
  msg?: string | null;
  actor?: string | null;
  [key: string]: unknown;
}

export interface TeamEvents {
  events?: TeamEvent[] | null;
  degraded?: boolean;
  error?: string | null;
}

/**
 * The decision register (surface/api/team_api.py, backed by
 * `decisions/<project>.json`): a static snapshot of pending owner decisions and
 * flags for one project, plus the append-only answer log folded in per item.
 * Answers are recorded only — nothing here is executed, no flag is flipped, no
 * gate is cleared.
 */
export type DecisionChoice = 'yes' | 'no' | 'rethink' | 'upgrade';

export interface DecisionGroup {
  id: string;
  name?: string | null;
  summary?: string | null;
}

/** One line of the append-only answer log, folded onto its item. */
export interface DecisionAnswer {
  answer_id: string;
  ts: string;
  choice: DecisionChoice | null;
  option?: string | null;
  note?: string | null;
}

export interface DecisionItem {
  id: string;
  group: string;
  kind: 'decision' | 'flag' | 'gate' | 'adr' | 'checklist';
  domain: string;
  title: string;
  question: string;
  context?: string | null;
  recommendation?: string | null;
  blocking: boolean | null;
  source: string;
  source_repo: 'harbor' | 'the-team' | 'vps';
  doc_date?: string | null;
  answer_shape: 'yes_no' | 'choice' | 'free_text';
  options?: string[] | null;
  /** A GATES.md row id (e.g. "G10") this item mirrors, or null. */
  gate?: string | null;
  /** The live GATES.md status cell for `gate`, read at GET time; null if unset or GATES.md is unreadable. */
  gate_status?: string | null;
  /** The latest answer-log line for this item, or null if never answered. */
  answer?: DecisionAnswer | null;
  answers_count?: number | null;
}

export interface DecisionCounts {
  total?: number | null;
  blocking?: number | null;
  answered?: number | null;
  unanswered?: number | null;
}

/** `GET /decisions/{project}`. `ok:false` (unknown project, no register, or an
 *  unreadable register) carries no groups/items/counts — read `ok` before those. */
export interface DecisionRegister {
  ok?: boolean;
  project?: string | null;
  as_of?: string | null;
  note?: string | null;
  groups?: DecisionGroup[] | null;
  items?: DecisionItem[] | null;
  counts?: DecisionCounts | null;
  degraded?: boolean;
  degraded_sources?: string[] | null;
  skipped_lines?: number | null;
  error?: string | null;
}

/** Body of `POST /decisions/{project}/{item_id}`. At least one of choice /
 *  option / a non-empty note is required — the service 400s otherwise. */
export interface DecisionAnswerInput {
  choice: DecisionChoice | null;
  option: string | null;
  note: string;
}

export interface DecisionAnswerResult {
  ok?: boolean;
  project?: string | null;
  item_id?: string | null;
  answer?: DecisionAnswer | null;
  answers_count?: number | null;
  ts?: string | null;
  error?: string | null;
}

export interface TaskSchedule {
  mode: 'off_peak' | 'anytime';
  not_before?: string;
  priority?: 'low' | 'medium' | 'high';
  depends_on?: string[];
}

export interface NewTaskInput {
  schedule?: TaskSchedule;
  budget?: { max_cost_usd: number };
  board: string;
  title: string;
  body: string;
  assignee: string;
  priority?: string;
  branch?: string;
  project?: string;
  workspace?: string;
  /** Set to true to create a structured brief instead of a free-text body. */
  contract?: boolean;
  objective?: string;
  acceptance?: string[];
  test_commands?: string[];
  risk?: string;
  worker?: string;
  reviewer?: string;
  scope?: { allowed_paths?: string[]; forbidden_paths?: string[] };
  max_runtime_minutes?: number;
  domain?: string;
}

export interface CreatedTask {
  acknowledgement?: string;
  ok?: boolean;
  task_id?: string | null;
  error?: string | null;
  degraded?: boolean;
}

// ---- Reads ----------------------------------------------------------------

const query = { staleTime: STALE_MS, retry: false, refetchOnWindowFocus: false } as const;

export function useTeamOverview() {
  return useQuery({ queryKey: ['team', 'overview'], queryFn: () => call<TeamOverview>('/overview'), ...query });
}

export function useTeamRoster() {
  return useQuery({ queryKey: ['team', 'team'], queryFn: () => call<TeamRoster>('/team'), ...query });
}

export function useAgentCapabilities(profile: string | null) {
  return useQuery({ queryKey: ['team', 'capabilities', profile],
    queryFn: () => call<AgentCapabilities>(`/capabilities?profile=${encodeURIComponent(profile!)}`),
    enabled: !!profile, ...query });
}

export function useTeamTask(board: string | null, id: string | null) {
  return useQuery({ queryKey: ['team', 'task', board, id],
    queryFn: () => call<TeamTaskDetail>(`/tasks/${encodeURIComponent(board!)}/${encodeURIComponent(id!)}`),
    enabled: !!board && !!id, refetchInterval: 15_000, ...query });
}

export function commentTask(board: string, id: string, text: string) {
  return call<{ ok?: boolean }>(`/tasks/${encodeURIComponent(board)}/${encodeURIComponent(id)}/comments`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ text }),
  });
}

export function taskAction(board: string, id: string, revision: number, action: TaskAction) {
  return call<{ ok?: boolean; status?: string }>(`/tasks/${encodeURIComponent(board)}/${encodeURIComponent(id)}/actions`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ ...action, revision }),
  });
}

/** The read-only execution queue across every project (`GET /queue`). */
export function useTeamQueue() {
  return useQuery({ queryKey: ['team', 'queue'], queryFn: () => call<TeamQueuePayload>('/queue'), refetchInterval: 30_000, ...query });
}

/** Kanban rows for one board, or the board list when no board is chosen yet. */
export function useTeamTasks(board: string | null, enabled = true) {
  return useQuery({
    queryKey: ['team', 'tasks', board ?? '*'],
    queryFn: () => call<TeamTasks>(board ? `/tasks?board=${encodeURIComponent(board)}` : '/tasks'),
    refetchInterval: 15_000,
    enabled,
    ...query,
  });
}

/** Runs for one project, or the project list when no project is chosen yet. */
export function useTeamRuns(project: string | null, enabled = true) {
  return useQuery({
    queryKey: ['team', 'runs', project ?? '*'],
    queryFn: () => call<TeamRuns>(project ? `/runs?project=${encodeURIComponent(project)}` : '/runs'),
    refetchInterval: 30_000,
    enabled,
    ...query,
  });
}

/** The cross-project work list (a run list under the DISJOINT join), per project. */
export function useTeamWork(project: string | null) {
  return useQuery({
    queryKey: ['team', 'work', project ?? '*'],
    queryFn: () => call<TeamWork>(project ? `/work?project=${encodeURIComponent(project)}` : '/work'),
    refetchInterval: 30_000,
    ...query,
  });
}

export interface RunUsage {
  status: 'reported' | 'partial' | 'unavailable';
  source?: string | null;
  model?: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  cached_input_tokens: number | null;
  cache_creation_input_tokens?: number | null;
  total_tokens: number | null;
}
export interface RunCost {
  status: 'reported' | 'estimated' | 'unavailable';
  amount_usd: number | null;
  currency: 'USD';
  rate_card?: string | null;
}
export interface RunBudget {
  reconciled_by?: 'operator';
  status: string;
  reason?: string | null;
  max_cost_usd?: number | null;
  reserved_usd?: number | null;
  exceeded?: boolean;
  enforcement?: 'cli_estimate' | 'admission_only';
}
export interface BudgetConfig {
  enabled: boolean;
  currency: 'USD';
  timezone: string;
  reset_hour: number;
  daily_usd: number;
  per_run_usd: number;
  project_daily_usd: number;
  projects: Record<string, { daily_usd?: number; per_run_usd?: number }>;
}
export interface BudgetBalance {
  project: string | null;
  day: string;
  resets_at: string;
  limit_usd: number;
  spent_usd: number;
  reserved_usd: number;
  remaining_usd: number;
  unknown_runs: number;
  exhausted: boolean;
}
export interface TeamBudgets {
  ok?: boolean;
  config?: BudgetConfig;
  global?: BudgetBalance;
  projects?: BudgetBalance[];
  error?: string;
}
export interface TeamUsage {
  ok?: boolean;
  runs?: number;
  known_cost_usd?: number;
  unpriced_runs?: number;
  legacy_runs?: number;
  input_tokens?: number;
  output_tokens?: number;
  cached_input_tokens?: number;
}
export function useTeamBudgets(project: string | null, enabled = true) {
  return useQuery({ queryKey: ['team', 'budgets', project ?? '*'], queryFn: () => call<TeamBudgets>(project ? `/budgets?project=${encodeURIComponent(project)}` : '/budgets'), refetchInterval: 10_000, enabled, ...query });
}
export function useTeamUsage(project: string | null, enabled = true) {
  return useQuery({ queryKey: ['team', 'usage', project ?? '*'], queryFn: () => call<TeamUsage>(project ? `/usage?project=${encodeURIComponent(project)}` : '/usage'), refetchInterval: 10_000, enabled, ...query });
}
export function saveTeamBudgets(config: BudgetConfig) {
  return call<TeamBudgets>('/budgets', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(config) });
}

/** Review verdict rows plus the measured coverage (`GET /reviews`). */
export function useTeamReviews(params: { project?: string | null; verdict?: string | null; severity?: string | null; limit?: number } = {}) {
  const qs = new URLSearchParams();
  if (params.project) qs.set('project', params.project);
  if (params.verdict) qs.set('verdict', params.verdict);
  if (params.severity) qs.set('severity', params.severity);
  if (params.limit) qs.set('limit', String(params.limit));
  const q = qs.toString();
  return useQuery({
    queryKey: ['team', 'reviews', params.project ?? '*', params.verdict ?? '*', params.severity ?? '*', params.limit ?? 50],
    queryFn: () => call<TeamReviews>(q ? `/reviews?${q}` : '/reviews'),
    refetchInterval: 30_000,
    ...query,
  });
}

/** One run's five-band detail. A 404 reads as `{ok:false}` inside the same envelope. */
export function useTeamWorkItem(project: string | null, taskId: string | null) {
  return useQuery({
    queryKey: ['team', 'work-item', project ?? '*', taskId ?? '*'],
    queryFn: () => call<WorkItemDetail>(`/work/${encodeURIComponent(project!)}/${encodeURIComponent(taskId!)}`),
    enabled: project != null && project.length > 0 && taskId != null && taskId.length > 0,
    ...query,
  });
}

/** The bounded log tail of one run. `refetchInterval` is the page's 5 s toggle. */
export function useTeamRunLog(project: string | null, taskId: string | null, refetchInterval: number | false = false) {
  return useQuery({
    queryKey: ['team', 'run-log', project ?? '*', taskId ?? '*'],
    queryFn: () => call<TeamRunLog>(`/runs/${encodeURIComponent(project!)}/${encodeURIComponent(taskId!)}/log?stream=stdout&tail=200`),
    enabled: project != null && taskId != null,
    refetchInterval,
    ...query,
  });
}

export function useTeamMemory() {
  return useQuery({ queryKey: ['team', 'memory'], queryFn: () => call<TeamMemory>('/memory'), ...query });
}

/**
 * The project registry. A missing or unreadable `projects.yaml` comes back as
 * `{"ok":false,"error":"registry unavailable"}` at HTTP 200, so this resolves to
 * the same degraded envelope as everything else here — the pages render the
 * reason, not an empty screen.
 */
export function useTeamProjects() {
  return useQuery({ queryKey: ['team', 'projects'], queryFn: () => call<TeamProjects>('/projects'), ...query });
}

/** One project, with its board's tasks and its runs when the service has them. */
export function useTeamProject(id: string | null) {
  return useQuery({
    queryKey: ['team', 'projects', id ?? '*'],
    queryFn: () => call<TeamProjectDetail>(`/projects/${encodeURIComponent(id!)}`),
    enabled: id != null && id.length > 0,
    ...query,
  });
}

export function useTeamGates() {
  return useQuery({ queryKey: ['team', 'gates'], queryFn: () => call<TeamGates>('/gates'), ...query });
}

export function useTeamEvents(limit = 50) {
  return useQuery({ queryKey: ['team', 'events', limit], queryFn: () => call<TeamEvents>(`/events?limit=${limit}`), ...query });
}

/** The decision register for one project, gate statuses and answers folded in. A
 *  404 (unknown project, no register file) reads as a degraded envelope, same as
 *  every other Team source — the page decides what "no register" looks like. */
export function useProjectDecisions(id: string | null, enabled = true) {
  return useQuery({
    queryKey: ['team', 'decisions', id ?? '*'],
    queryFn: () => call<DecisionRegister>(`/decisions/${encodeURIComponent(id!)}`),
    enabled: enabled && id != null && id.length > 0,
    ...query,
  });
}

// ---- The one write --------------------------------------------------------

/**
 * Create a task on a board. The service shells out to the Hermes kanban CLI;
 * a refusal comes back as `{ok:false,error}` at HTTP 200 or as a non-200, and
 * both land in the same envelope so the form can show the service's own text.
 */
export function createTask(body: NewTaskInput) {
  return call<CreatedTask>('/tasks', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify(body),
  });
}

/**
 * Record an answer for one decision-register item. This only ever appends to
 * the answer log on the VPS: nothing is executed, no flag is flipped, no gate
 * is cleared. A refusal (bad choice/option, note too long, unknown item) comes
 * back as `{ok:false,error}` in the same envelope as every other Team call.
 */
export function answerDecision(project: string, itemId: string, body: DecisionAnswerInput) {
  return call<DecisionAnswerResult>(`/decisions/${encodeURIComponent(project)}/${encodeURIComponent(itemId)}`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify(body),
  });
}
