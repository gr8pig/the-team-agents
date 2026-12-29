// The "New task" sheet, shared by Team › Tasks and one project's page.
//
// A two-step composer for schemas/task.schema.json: step one names what and
// where, step two writes the contract (objective, acceptance, test commands,
// risk, worker, reviewer, scope, runtime). The contract is stored as a fenced
// JSON block after the prose in the kanban body; the run-space task_id is minted
// at dispatch, which is owner-gated, so the preview shows the placeholder the
// runner will replace. Refusals stay verbatim and are never retried.
import React, { useEffect, useMemo, useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { ArrowLeft, ArrowRight, Plus, X } from 'lucide-react';
import { Badge, ErrorBox } from '../../ui';
import { createTask, type NewTaskInput } from '../../team-api';
import { useToast } from '../../toast';
import { CopyButton, Sheet } from './common';
import { PROFILES, PROJECTS, type RegistryDomain, type RegistryProfile } from '../../registry.generated';
import { policyForRisk, type PolicyClass } from '../work/bands';

const PRIORITIES = ['low', 'medium', 'high'] as const;
type Priority = (typeof PRIORITIES)[number];
type Risk = 'low' | 'medium' | 'high';
type Worker = 'claude' | 'codex' | 'hermes';
type Reviewer = 'claude' | 'codex' | 'hermes' | 'human';

const WORKERS: Worker[] = ['claude', 'codex', 'hermes'];
const REVIEWERS: Reviewer[] = ['claude', 'codex', 'hermes', 'human'];

/** Roster names as suggestions, grouped by project with the selected project's profile
 *  first. The field stays free text; the generated registry is the source, so a profile
 *  added to profiles/ appears here without editing this file. */
function assigneeOptions(selectedProject: string): RegistryProfile[] {
  const order = new Map<string, number>();
  PROJECTS.forEach((project, index) => order.set(project.id, index));
  const group = (profile: RegistryProfile): [number, number] => {
    if (profile.project === selectedProject) return [0, 0];
    if (profile.project != null && order.has(profile.project)) return [1, order.get(profile.project)!];
    return [2, 0];
  };
  return [...PROFILES].sort((a, b) => {
    const [ga, oa] = group(a);
    const [gb, ob] = group(b);
    return ga - gb || oa - ob;
  });
}

interface FormState {
  project: string;
  board: string;
  domain: string;
  title: string;
  assignee: string;
  priority: Priority;
  objective: string;
  acceptance: string[];
  testCommands: string[];
  risk: Risk | '';
  worker: Worker;
  reviewer: Reviewer | '';
  allowedPaths: string[];
  forbiddenPaths: string[];
  maxRuntime: string;
  maxCost: string;
  timing: 'off_peak' | 'anytime';
}

const emptyForm = (board: string): FormState => ({
  project: '',
  board,
  domain: '',
  title: '',
  assignee: '',
  priority: 'medium',
  objective: '',
  acceptance: [''],
  testCommands: [],
  risk: '',
  worker: 'codex',
  reviewer: '',
  allowedPaths: [],
  forbiddenPaths: [],
  maxRuntime: '',
  maxCost: '',
  timing: 'off_peak',
});

const clean = (rows: string[]): string[] => rows.map((s) => s.trim()).filter((s) => s.length > 0);

/** The full task.schema.json document the runner will be handed once dispatched.
 *  Mirrors the-team's compose_task_contract: the run-space id is a placeholder. */
function contractPreview(form: FormState): Record<string, unknown> {
  const acceptance = clean(form.acceptance);
  const testCommands = clean(form.testCommands);
  const allowed = clean(form.allowedPaths);
  const forbidden = clean(form.forbiddenPaths);
  const maxRuntime = form.maxRuntime.trim() ? Number(form.maxRuntime.trim()) : NaN;
  const contract: Record<string, unknown> = {
    task_id: 't_000000', // minted at dispatch; this is the placeholder the composer emits
    project: form.project || 'unassigned',
    title: form.title.trim(),
    worker: form.worker,
    objective: form.objective.trim(),
    acceptance,
    test_commands: testCommands,
    schedule: { mode: form.timing, priority: form.priority },
  };
  if (form.risk) contract.risk = form.risk;
  if (form.reviewer) contract.reviewer = form.reviewer;
  if (allowed.length > 0 || forbidden.length > 0) {
    const scope: Record<string, string[]> = {};
    if (allowed.length > 0) scope.allowed_paths = allowed;
    if (forbidden.length > 0) scope.forbidden_paths = forbidden;
    contract.scope = scope;
  }
  if (Number.isFinite(maxRuntime)) contract.max_runtime_minutes = maxRuntime;
  if (form.maxCost.trim() && Number.isFinite(Number(form.maxCost))) contract.budget = { max_cost_usd: Number(form.maxCost) };
  if (form.domain) contract.domain = form.domain;
  return contract;
}

export interface TaskDraft {
  title?: string;
  objective?: string;
  project?: string;
  assignee?: string;
  domain?: string;
}

export function NewTaskSheet({
  open,
  onClose,
  boardOptions,
  defaultBoard,
  onCreated,
  initial,
}: {
  open: boolean;
  onClose: () => void;
  /** Boards the control plane reported; the default one is merged in when missing. */
  boardOptions: string[];
  defaultBoard?: string | null;
  onCreated?: (board: string, id: string) => void;
  initial?: TaskDraft;
}) {
  const qc = useQueryClient();
  const { toast } = useToast();
  const buildInitialForm = () => {
    const board = defaultBoard ?? boardOptions[0] ?? '';
    const project = initial?.project ?? PROJECTS.find((p) => p.id === board)?.id ?? '';
    return {
      ...emptyForm(board),
      project,
      domain: initial?.domain ?? '',
      assignee: initial?.assignee ?? PROFILES.find((p) => p.project === project)?.name ?? '',
      title: initial?.title?.slice(0, 200) ?? '',
      objective: initial?.objective ?? '',
    };
  };

  const [form, setForm] = useState<FormState>(() => buildInitialForm());
  const [step, setStep] = useState<1 | 2>(1);
  const [posting, setPosting] = useState(false);
  const [postError, setPostError] = useState<string | null>(null);

  // Board polling must not reset a brief while the user is editing it.
  useEffect(() => {
    if (!open) return;
    setForm(buildInitialForm());
    setStep(1);
    setPostError(null);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, defaultBoard, initial]);

  const boardList = form.board && !boardOptions.includes(form.board) ? [form.board, ...boardOptions] : boardOptions;
  const project = PROJECTS.find((p) => p.id === form.project);
  const domains: RegistryDomain[] = project?.domains ?? [];

  const update = (patch: Partial<FormState>) => setForm((f) => ({ ...f, ...patch }));
  const setProject = (id: string) => update({ project: id, board: id, domain: '', assignee: PROFILES.find((p) => p.project === id)?.name ?? form.assignee });

  const step1Valid = form.title.trim().length > 0 && form.board.trim().length > 0 && form.assignee.trim().length > 0 && form.project.length > 0;
  const step2Valid = form.objective.trim().length > 0 && clean(form.acceptance).length > 0 && form.risk !== '';

  const previewJson = useMemo(() => JSON.stringify(contractPreview(form), null, 2), [form]);

  const submit = async () => {
    if (!step1Valid) {
      setPostError('Title, board, project and assignee are required.');
      setStep(1);
      return;
    }
    if (!step2Valid) {
      setPostError('An objective, at least one acceptance criterion and an explicit risk class are required.');
      return;
    }
    setPosting(true);
    if (form.maxCost.trim() && (!Number.isFinite(Number(form.maxCost)) || Number(form.maxCost) < 0)) {
      setPosting(false); setPostError('The run budget must be a non-negative USD amount.'); return;
    }
    setPostError(null);
    const body: NewTaskInput = {
      board: form.board.trim(),
      title: form.title.trim(),
      body: '',
      assignee: form.assignee.trim(),
      contract: true,
      priority: form.priority,
      project: form.project,
      objective: form.objective.trim(),
      acceptance: clean(form.acceptance),
      test_commands: clean(form.testCommands),
      risk: form.risk,
      worker: form.worker,
      schedule: { mode: form.timing, priority: form.priority },
      ...(form.reviewer ? { reviewer: form.reviewer } : {}),
      ...(form.domain ? { domain: form.domain } : {}),
    };
    if (clean(form.allowedPaths).length > 0 || clean(form.forbiddenPaths).length > 0) {
      body.scope = {
        ...(clean(form.allowedPaths).length > 0 ? { allowed_paths: clean(form.allowedPaths) } : {}),
        ...(clean(form.forbiddenPaths).length > 0 ? { forbidden_paths: clean(form.forbiddenPaths) } : {}),
      };
    }
    const minutes = form.maxRuntime.trim() ? Number(form.maxRuntime.trim()) : NaN;
    if (Number.isFinite(minutes)) body.max_runtime_minutes = minutes;
    if (form.maxCost.trim()) body.budget = { max_cost_usd: Number(form.maxCost) };

    const result = await createTask(body);
    setPosting(false);
    const created = result.data;
    if (result.degraded || created?.ok !== true || !created.task_id) {
      setPostError(created?.error ?? result.error ?? 'The control plane refused the task.');
      return;
    }
    toast(created.acknowledgement ?? `Saved draft ${created.task_id} on ${body.board}`);
    onClose();
    // Refresh: the new row comes from the kanban database, not from the POST.
    await Promise.all([
      qc.invalidateQueries({ queryKey: ['team', 'tasks'] }),
      qc.invalidateQueries({ queryKey: ['team', 'projects'] }),
    ]);
    onCreated?.(body.board, created.task_id);
  };

  return (
    <Sheet
      open={open}
      title="New task"
      onClose={onClose}
      footer={
        <div className="flex items-center justify-between gap-2">
          <span className="text-xs text-text-3">Step {step} of 2</span>
          <div className="flex items-center justify-end gap-2">
            <button type="button" onClick={onClose} className="h-9 rounded-control border border-line bg-surface-2 px-4 text-sm font-medium text-text">
              Cancel
            </button>
            {step === 2 ? (
              <button type="button" onClick={() => { setPostError(null); setStep(1); }} className="h-9 rounded-control border border-line bg-surface-2 px-3 text-sm font-medium text-text">
                <ArrowLeft size={14} className="mr-1 inline" /> Back
              </button>
            ) : null}
            {step === 1 ? (
              <button type="button" onClick={() => { setPostError(null); setStep(2); }} disabled={!step1Valid} className="btn-primary h-9 rounded-control px-4 text-sm font-medium disabled:opacity-50">
                Next <ArrowRight size={14} className="ml-1 inline" />
              </button>
            ) : (
              <button type="button" onClick={() => void submit()} disabled={posting || !step2Valid} className="btn-primary h-9 rounded-control px-4 text-sm font-medium disabled:opacity-50">
                {posting ? 'Saving…' : 'Save to plan'}
              </button>
            )}
          </div>
        </div>
      }
    >
      <div className="space-y-3">
        {postError ? <ErrorBox title="Not created" description={postError} /> : null}

        {step === 1 ? (
          <>
            <FormField label="Project">
              <select
                value={form.project}
                onChange={(e) => setProject(e.target.value)}
                className="w-full rounded-control border border-line bg-surface-2 px-3 py-2 text-sm text-text outline-none focus:border-primary"
              >
                <option value="">choose a project</option>
                {PROJECTS.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
              </select>
            </FormField>
            <FormField label="Board">
              <select
                aria-label="Board"
                value={form.board}
                onChange={(e) => update({ board: e.target.value })}
                className="w-full rounded-control border border-line bg-surface-2 px-3 py-2 text-sm text-text outline-none focus:border-primary"
              >
                {boardList.length === 0 ? <option value="">no boards reported</option> : null}
                {boardList.map((b) => <option key={b} value={b}>{b}</option>)}
              </select>
            </FormField>
            <FormField label="Domain">
              <select
                value={form.domain}
                onChange={(e) => update({ domain: e.target.value })}
                className="w-full rounded-control border border-line bg-surface-2 px-3 py-2 text-sm text-text outline-none focus:border-primary"
              >
                <option value="">unassigned</option>
                {domains.map((d) => <option key={d.id} value={d.id}>{d.name}</option>)}
              </select>
            </FormField>
            <FormField label="Title">
              <input
                aria-label="Title"
                value={form.title}
                onChange={(e) => update({ title: e.target.value })}
                placeholder="One line the runner can act on"
                className="w-full rounded-control border border-line bg-surface-2 px-3 py-2 text-sm text-text outline-none focus:border-primary"
              />
            </FormField>
            <FormField label="Assignee">
              <>
                <input
                  aria-label="Assignee"
                  value={form.assignee}
                  onChange={(e) => update({ assignee: e.target.value })}
                  list="team-assignees"
                  placeholder="profile name — free text allowed"
                  className="w-full rounded-control border border-line bg-surface-2 px-3 py-2 text-sm text-text outline-none focus:border-primary"
                />
                <datalist id="team-assignees">
                  {assigneeOptions(form.project).map((profile) => <option key={profile.name} value={profile.name} />)}
                </datalist>
              </>
            </FormField>
            <FormField label="Priority">
              <select
                value={form.priority}
                onChange={(e) => update({ priority: e.target.value as Priority })}
                className="w-full rounded-control border border-line bg-surface-2 px-3 py-2 text-sm text-text outline-none focus:border-primary"
              >
                {PRIORITIES.map((p) => <option key={p} value={p}>{p}</option>)}
              </select>
            </FormField>
          </>
        ) : (
          <>
            <FormField label="Objective">
              <textarea
                aria-label="Objective"
                value={form.objective}
                onChange={(e) => update({ objective: e.target.value })}
                rows={5}
                placeholder="What done looks like, in the agent's own terms"
                className="w-full resize-y rounded-control border border-line bg-surface-2 px-3 py-2 text-sm text-text outline-none focus:border-primary"
              />
            </FormField>
            <StringList label="Acceptance criteria (at least one)" rows={form.acceptance} onChange={(rows) => update({ acceptance: rows })} placeholder="A criterion the review will be judged against" min={1} />

            <FormField label="Execution timing">
              <select aria-label="Execution timing" value={form.timing} onChange={(e) => update({ timing: e.target.value as FormState['timing'] })} className="w-full rounded-control border border-line bg-surface-2 px-3 py-2 text-sm text-text">
                <option value="off_peak" disabled={form.worker !== 'codex'}>Wait for cheaper Flash pricing</option>
                <option value="anytime">As soon as approved</option>
              </select>
              <p className="mt-2 text-xs leading-5 text-text-2">{form.timing === 'off_peak' ? 'Save the brief now. After approval and runner dispatch, Python waits for a verified off-peak window without using model tokens.' : 'Allow execution after approval, including during peak pricing.'}</p>
            </FormField>

            <div>
              <div className="mb-1 text-xs font-medium uppercase tracking-[0.08em] text-text-3">Risk</div>
              <div className="space-y-2">
                {(['low', 'medium', 'high'] as Risk[]).map((risk) => (
                  <RiskCard key={risk} risk={risk} selected={form.risk === risk} onSelect={() => update({ risk })} />
                ))}
              </div>
              {form.risk === '' ? <p className="mt-2 text-xs text-[#E79800]">Choose the level of review this work needs.</p> : null}
            </div>

            <details className="border-t border-line-2 pt-3">
              <summary className="cursor-pointer text-sm font-medium text-primary">Advanced · engine, checks, scope, and task contract</summary>
              <div className="mt-4 space-y-4">
              <StringList label="Test commands" rows={form.testCommands} onChange={(rows) => update({ testCommands: rows })} placeholder="e.g. npm test" />
            <div className="grid gap-3 sm:grid-cols-2">
              <FormField label="Worker">
                <select aria-label="Worker" value={form.worker} onChange={(e) => update({ worker: e.target.value as Worker, timing: e.target.value === 'codex' ? form.timing : 'anytime' })} className="w-full rounded-control border border-line bg-surface-2 px-3 py-2 text-sm text-text outline-none focus:border-primary">
                  {WORKERS.map((w) => <option key={w} value={w}>{w}</option>)}
                </select>
              </FormField>
              <FormField label="Reviewer">
                <select value={form.reviewer} onChange={(e) => update({ reviewer: e.target.value as Reviewer })} className="w-full rounded-control border border-line bg-surface-2 px-3 py-2 text-sm text-text outline-none focus:border-primary">
                  <option value="">none</option>
                  {REVIEWERS.map((r) => <option key={r} value={r}>{r}</option>)}
                </select>
              </FormField>
            </div>
            {form.risk === 'high' && form.worker === 'hermes' ? (
              <ErrorBox title="Refused by policy" description="risk: high with worker: hermes is refused: policy.yaml requires a human plan approval first." />
            ) : null}
            {form.risk !== '' && form.reviewer === form.worker ? (
              <p className="text-xs text-[#E79800]">policy.yaml requires the reviewer to differ from the worker (2-model review rule).</p>
            ) : null}

            <StringList label="Allowed paths (scope)" rows={form.allowedPaths} onChange={(rows) => update({ allowedPaths: rows })} placeholder="relative path, e.g. src/app" />
            <StringList label="Forbidden paths (scope)" rows={form.forbiddenPaths} onChange={(rows) => update({ forbiddenPaths: rows })} placeholder="relative path, e.g. migrations" />
            <FormField label="Max runtime (minutes)">
              <input
                value={form.maxRuntime}
                onChange={(e) => update({ maxRuntime: e.target.value.replace(/[^0-9]/g, '') })}
                inputMode="numeric"
                placeholder="45"
                className="w-full rounded-control border border-line bg-surface-2 px-3 py-2 text-sm text-text outline-none focus:border-primary"
              />
            </FormField>

            <div>
              <div className="mb-1 flex items-center justify-between">
                <FormField label="Run budget (USD, optional)">
                  <input type="number" min="0" step="0.01" value={form.maxCost} onChange={(e) => update({ maxCost: e.target.value })} placeholder="Use the shared per-run limit" className="w-full rounded-control border border-line bg-surface-2 px-3 py-2 text-sm text-text" />
                  <p className="mt-1 text-xs text-text-2">Tightens the runner cap. Shared daily and project limits still apply.</p>
                </FormField>
              </div>
              <div className="mb-1 flex items-center justify-between">
                <span className="text-xs font-medium uppercase tracking-[0.08em] text-text-3">Contract preview</span>
                <CopyButton value={previewJson} label="Copy" title="Copy the contract that will be handed to the runner" />
              </div>
              <pre className="max-h-[36vh] overflow-auto rounded-control bg-[#19213D] p-3 font-mono text-[11px] leading-5 text-[#E3E6EA]">{previewJson}</pre>
              <p className="mt-1 text-xs text-text-3">
                The runner assigns the run ID when this task is scheduled.
              </p>
            </div>
              </div>
            </details>
          </>
        )}

        <p className="text-xs text-text-3">
          {form.timing === 'off_peak' ? 'Saving creates a draft for review and runner dispatch. Its off-peak rule stays with the saved brief.' : 'Saving creates a draft. Open the task and choose Start task when its brief is ready.'}
        </p>
      </div>
    </Sheet>
  );
}

function RiskCard({ risk, selected, onSelect }: { risk: Risk; selected: boolean; onSelect: () => void }) {
  const policy: PolicyClass | null = policyForRisk(risk);
  return (
    <button
      type="button"
      onClick={onSelect}
      aria-pressed={selected}
      className={`w-full rounded-control border p-3 text-left transition ${selected ? 'border-primary bg-surface-2' : 'border-line bg-surface-2 hover:border-primary'}`}
    >
      <div className="flex items-center gap-2">
        <span className="text-sm font-medium text-text">{risk}</span>
        {selected ? <Badge label="selected" tone="blue" /> : null}
      </div>
      <p className="mt-1 text-sm leading-6 text-text-2">{risk === 'low' ? 'Routine, limited changes with tests and automated review.' : risk === 'medium' ? 'Changes that need a second model to review and a human to merge.' : 'Sensitive work: a human approves the plan, with security review before release.'}</p>
      {policy?.human_required ? <span className="mt-2 inline-block text-xs text-text-2">Human approval required</span> : null}
    </button>
  );
}

function StringList({ label, rows, onChange, placeholder, min = 0 }: { label: string; rows: string[]; onChange: (rows: string[]) => void; placeholder?: string; min?: number }) {
  const update = (i: number, value: string) => {
    const next = rows.slice();
    next[i] = value;
    onChange(next);
  };
  const add = () => onChange([...rows, '']);
  const remove = (i: number) => onChange(rows.filter((_, idx) => idx !== i));
  return (
    <div>
      <div className="mb-1 flex items-center justify-between">
        <span className="text-xs font-medium uppercase tracking-[0.08em] text-text-3">{label}</span>
        <button type="button" onClick={add} className="inline-flex items-center gap-1 text-xs font-medium text-primary hover:underline">
          <Plus size={12} /> add
        </button>
      </div>
      <div className="space-y-1.5">
        {rows.length === 0 ? <p className="text-xs text-text-3">None.</p> : null}
        {rows.map((row, i) => (
          <div key={i} className="flex items-center gap-1.5">
            <input
              value={row}
              onChange={(e) => update(i, e.target.value)}
              placeholder={placeholder}
              aria-label={`${label} ${i + 1}`}
              className="min-w-0 flex-1 rounded-control border border-line bg-surface-2 px-3 py-2 text-sm text-text outline-none focus:border-primary"
            />
            {rows.length > min ? (
              <button type="button" onClick={() => remove(i)} aria-label={`Remove ${label}`} className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-control border border-line bg-surface-2 text-text-2">
                <X size={13} />
              </button>
            ) : null}
          </div>
        ))}
      </div>
    </div>
  );
}

function FormField({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <label className="block">
      <span className="mb-1 block text-xs font-medium uppercase tracking-[0.08em] text-text-3">{label}</span>
      {children}
    </label>
  );
}
