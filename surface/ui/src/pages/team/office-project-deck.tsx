import React, { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import {
  AlertTriangle,
  BookOpen,
  CheckCircle2,
  Clock,
  Coins,
  FileCheck2,
  ListTodo,
  PlayCircle,
  Plus,
  RefreshCw,
  Send,
  ShieldAlert,
  Terminal,
  UserCheck,
  X,
} from 'lucide-react';
import {
  answerDecision,
  useProjectDecisions,
  useTeamBudgets,
  useTeamRunLog,
  useTeamRuns,
  useTeamTasks,
  useTeamUsage,
  LOG_REFRESH_MS,
  type DecisionChoice,
  type DecisionItem,
  type TeamRun,
  type TeamTask,
} from '../../team-api';
import { useToast } from '../../toast';
import { FloorJournal } from './office-floor-log';

export type DeckTab = 'tasks' | 'decisions' | 'runs' | 'budgets' | 'standup';

export interface ProjectDeckProps {
  floorId: string;
  projectId: string | null;
  projectName: string;
  floorLevel: number;
  demo?: boolean;
  sampleTasks?: TeamTask[];
  activeTab?: DeckTab;
  onTabChange?: (tab: DeckTab) => void;
  onSelectTask?: (task: TeamTask) => void;
  onNewTask?: () => void;
  onClose?: () => void;
}

export function ProjectDeck({
  floorId,
  projectId,
  projectName,
  floorLevel,
  demo = false,
  sampleTasks = [],
  activeTab: controlledTab,
  onTabChange,
  onSelectTask,
  onNewTask,
  onClose,
}: ProjectDeckProps) {
  const [internalTab, setInternalTab] = useState<DeckTab>('tasks');
  const activeTab = controlledTab ?? internalTab;
  const setTab = (tab: DeckTab) => {
    setInternalTab(tab);
    onTabChange?.(tab);
  };

  const tasksQuery = useTeamTasks(projectId, !demo);
  const tasks = demo ? sampleTasks : tasksQuery.data?.data?.tasks ?? [];
  const projectTasks = projectId ? tasks.filter((t) => (t.project ?? t.board) === projectId) : tasks;

  const decisionsQuery = useProjectDecisions(projectId, !demo);
  const decisionItems = demo ? [] : decisionsQuery.data?.data?.items ?? [];
  const pendingDecisionsCount = decisionItems.filter((d) => !d.answer).length;

  const runsQuery = useTeamRuns(projectId, !demo);
  const runs = demo ? [] : runsQuery.data?.data?.runs ?? [];

  return (
    <div className="office-project-deck" role="region" aria-label={`Project operations deck for ${projectName}`}>
      <header className="deck-header">
        <div className="deck-header-info">
          <span className="deck-floor-tag">FLOOR {floorLevel} · OPERATIONS DECK</span>
          <h2 className="deck-title">{projectName}</h2>
        </div>
        <div className="deck-header-actions">
          {onNewTask ? (
            <button
              type="button"
              className="deck-btn-primary"
              onClick={onNewTask}
              title="Dispatch new task on this project's board"
            >
              <Plus size={14} /> New task
            </button>
          ) : null}
          {onClose ? (
            <button
              type="button"
              className="deck-btn-close"
              onClick={onClose}
              title="Close operations deck"
              aria-label="Close operations deck"
            >
              <X size={16} />
            </button>
          ) : null}
        </div>
      </header>

      <nav className="deck-nav" aria-label="Deck sections">
        <button
          type="button"
          className={`deck-nav-tab ${activeTab === 'tasks' ? 'is-active' : ''}`}
          onClick={() => setTab('tasks')}
        >
          <ListTodo size={14} /> Tasks
          <span className="deck-nav-badge">{projectTasks.length}</span>
        </button>
        <button
          type="button"
          className={`deck-nav-tab ${activeTab === 'decisions' ? 'is-active' : ''}`}
          onClick={() => setTab('decisions')}
        >
          <FileCheck2 size={14} /> Decisions
          {pendingDecisionsCount > 0 ? (
            <span className="deck-nav-badge is-warning">{pendingDecisionsCount}</span>
          ) : (
            <span className="deck-nav-badge">{decisionItems.length}</span>
          )}
        </button>
        <button
          type="button"
          className={`deck-nav-tab ${activeTab === 'runs' ? 'is-active' : ''}`}
          onClick={() => setTab('runs')}
        >
          <PlayCircle size={14} /> Runner jobs
          <span className="deck-nav-badge">{runs.length}</span>
        </button>
        <button
          type="button"
          className={`deck-nav-tab ${activeTab === 'budgets' ? 'is-active' : ''}`}
          onClick={() => setTab('budgets')}
        >
          <Coins size={14} /> Budgets & Usage
        </button>
        <button
          type="button"
          className={`deck-nav-tab ${activeTab === 'standup' ? 'is-active' : ''}`}
          onClick={() => setTab('standup')}
        >
          <BookOpen size={14} /> Daily Standup
        </button>
      </nav>

      <div className="deck-body">
        {demo ? <p className="office-muted">Sample office · Tasks are illustrative. Connect your team for decisions, runs and budgets.</p> : null}
        {!demo && activeTab === 'tasks' && (tasksQuery.data?.degraded || (tasksQuery.data?.data as { ok?: boolean } | undefined)?.ok === false || tasksQuery.isError) ? <FeedError message="Task feed unavailable" retry={() => tasksQuery.refetch()} /> :
         !demo && activeTab === 'decisions' && (decisionsQuery.data?.degraded || decisionsQuery.data?.data?.ok === false || decisionsQuery.isError) ? <FeedError message="Decision register unavailable" retry={() => decisionsQuery.refetch()} /> :
         !demo && activeTab === 'runs' && (runsQuery.data?.degraded || runsQuery.data?.data?.degraded || runsQuery.isError) ? <FeedError message="Runner feed unavailable" retry={() => runsQuery.refetch()} /> : <>

        {activeTab === 'tasks' ? (
          <TasksSection
            tasks={projectTasks}
            isLoading={!demo && tasksQuery.isLoading}
            onSelectTask={onSelectTask}
            onNewTask={onNewTask}
          />
        ) : null}

        {activeTab === 'decisions' ? (
          <DecisionsSection
            projectId={projectId}
            demo={demo}
            items={decisionItems}
            isLoading={!demo && decisionsQuery.isLoading}
          />
        ) : null}

        {activeTab === 'runs' ? (
          <RunsSection
            projectId={projectId}
            runs={runs}
            isLoading={!demo && runsQuery.isLoading}
          />
        ) : null}

        {activeTab === 'budgets' ? (
          <BudgetsSection projectId={projectId} demo={demo} />
        ) : null}

        {activeTab === 'standup' ? (
          <div className="deck-standup-wrap">
            <FloorJournal floor={floorId} demo={demo} />
          </div>
        ) : null}
        </>}
      </div>
    </div>
  );
}

// ----------------------------------------------------------------------------
// 1. Tasks Section
// ----------------------------------------------------------------------------

function TasksSection({
  tasks,
  isLoading,
  onSelectTask,
  onNewTask,
}: {
  tasks: TeamTask[];
  isLoading: boolean;
  onSelectTask?: (task: TeamTask) => void;
  onNewTask?: () => void;
}) {
  const [filter, setFilter] = useState<'all' | 'running' | 'blocked' | 'todo' | 'done'>('all');

  const filtered = tasks.filter((t) => {
    if (filter === 'running') return t.status === 'running' || t.status === 'in_progress';
    if (filter === 'blocked') return t.status === 'blocked' || t.status === 'needs_human';
    if (filter === 'todo') return t.status === 'todo' || t.status === 'pending';
    if (filter === 'done') return t.status === 'done' || t.status === 'completed';
    return true;
  });

  return (
    <div className="deck-section-tasks">
      <div className="deck-subbar">
        <div className="deck-filter-pills" role="radiogroup" aria-label="Task status filters">
          <button
            type="button"
            className={`deck-pill ${filter === 'all' ? 'is-active' : ''}`}
            onClick={() => setFilter('all')}
          >
            All ({tasks.length})
          </button>
          <button
            type="button"
            className={`deck-pill ${filter === 'running' ? 'is-active' : ''}`}
            onClick={() => setFilter('running')}
          >
            Running ({tasks.filter((t) => t.status === 'running' || t.status === 'in_progress').length})
          </button>
          <button
            type="button"
            className={`deck-pill ${filter === 'blocked' ? 'is-active' : ''}`}
            onClick={() => setFilter('blocked')}
          >
            Blocked ({tasks.filter((t) => t.status === 'blocked' || t.status === 'needs_human').length})
          </button>
          <button
            type="button"
            className={`deck-pill ${filter === 'todo' ? 'is-active' : ''}`}
            onClick={() => setFilter('todo')}
          >
            Todo ({tasks.filter((t) => t.status === 'todo' || t.status === 'pending').length})
          </button>
          <button
            type="button"
            className={`deck-pill ${filter === 'done' ? 'is-active' : ''}`}
            onClick={() => setFilter('done')}
          >
            Done ({tasks.filter((t) => t.status === 'done' || t.status === 'completed').length})
          </button>
        </div>
      </div>

      {isLoading ? (
        <div className="deck-state-box">Loading tasks from board…</div>
      ) : filtered.length === 0 ? (
        <div className="deck-state-box">
          <p>No tasks match this filter.</p>
          {onNewTask ? (
            <button type="button" className="deck-btn-secondary" onClick={onNewTask}>
              <Plus size={13} /> Create first task
            </button>
          ) : null}
        </div>
      ) : (
        <div className="deck-task-list" role="list">
          {filtered.map((task) => {
            const isBlocked = task.status === 'blocked' || task.status === 'needs_human';
            const isRunning = task.status === 'running' || task.status === 'in_progress';
            return (
              <div
                key={task.id}
                className={`deck-task-card ${isBlocked ? 'is-blocked' : isRunning ? 'is-running' : ''}`}
                role="listitem"
                tabIndex={0}
                onClick={() => onSelectTask?.(task)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter' || e.key === ' ') {
                    e.preventDefault();
                    onSelectTask?.(task);
                  }
                }}
              >
                <div className="deck-task-header">
                  <span className={`deck-status-badge is-${task.status}`}>{task.status}</span>
                  {task.priority ? (
                    <span className={`deck-priority-badge is-${task.priority}`}>{task.priority}</span>
                  ) : null}
                  <span className="deck-task-id">{task.id}</span>
                </div>
                <h4 className="deck-task-title">{task.title}</h4>
                <div className="deck-task-footer">
                  <span className="deck-task-assignee">
                    <UserCheck size={12} /> {task.assignee ?? 'Unassigned'}
                  </span>
                  {task.created_at ? (
                    <span className="deck-task-time">
                      <Clock size={12} /> {new Date(task.created_at).toLocaleDateString()}
                    </span>
                  ) : null}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

// ----------------------------------------------------------------------------
// 2. Decisions Register & Answering Section
// ----------------------------------------------------------------------------
function DecisionsSection({
  projectId,
  demo,
  items,
  isLoading,
}: {
  projectId: string | null;
  demo: boolean;
  items: DecisionItem[];
  isLoading: boolean;
}) {
  const qc = useQueryClient();
  const { toast } = useToast();
  const [answeringId, setAnsweringId] = useState<string | null>(null);
  const [selectedChoice, setSelectedChoice] = useState<string>('');
  const [reason, setReason] = useState<string>('');
  const [submitting, setSubmitting] = useState(false);

  const handleStartAnswer = (item: DecisionItem) => {
    setAnsweringId(item.id);
    setSelectedChoice(item.options?.[0] ?? 'yes');
    setReason('');
  };

  const handleCancelAnswer = () => {
    setAnsweringId(null);
    setSelectedChoice('');
    setReason('');
  };

  const handleSubmitAnswer = async (itemId: string) => {
    if (demo || !projectId || !selectedChoice.trim()) return;
    setSubmitting(true);
    try {
      const isChoice = ['yes', 'no', 'rethink', 'upgrade'].includes(selectedChoice.toLowerCase());
      const res = await answerDecision(projectId, itemId, {
        choice: isChoice ? (selectedChoice.toLowerCase() as DecisionChoice) : null,
        option: isChoice ? null : selectedChoice.trim(),
        note: reason.trim() || 'Recorded from isometric office operations deck.',
      });
      if (!res.degraded && res.data?.ok === true) {
        toast(`Founder decision recorded for ${itemId}`, 'success');
        qc.invalidateQueries({ queryKey: ['team', 'decisions', projectId] });
        handleCancelAnswer();
      } else {
        toast(res.error ?? 'Failed to record decision.', 'error');
      }
    } catch (e) {
      toast(e instanceof Error ? e.message : 'Network error recording decision.', 'error');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="deck-section-decisions">
      <div className="deck-gate-notice">
        <ShieldAlert size={16} />
        <div>
          <strong>Founder decisions</strong>
          <p>Your answer is saved to the project decision register for the team to act on.</p>
        </div>
      </div>

      {isLoading ? (
        <div className="deck-state-box">Loading decision register…</div>
      ) : items.length === 0 ? (
        <div className="deck-state-box">
          <CheckCircle2 size={24} className="deck-state-icon-ok" />
          <p>No open or recorded decisions found in the register for this project.</p>
        </div>
      ) : (
        <div className="deck-decision-list">
          {items.map((item) => {
            const isAnswering = answeringId === item.id;
            const answered = item.answer != null;
            const options = item.options?.length
              ? item.options
              : ['yes', 'no', 'rethink', 'upgrade'];

            return (
              <div
                key={item.id}
                className={`deck-decision-card ${answered ? 'is-answered' : 'is-pending'}`}
              >
                <div className="deck-decision-meta">
                  <span className="deck-decision-id">{item.id}</span>
                  {item.gate ? <span className="deck-gate-badge">{item.gate}</span> : null}
                  {answered ? (
                    <span className="deck-decision-badge-done">
                      <CheckCircle2 size={12} /> Answered
                    </span>
                  ) : (
                    <span className="deck-decision-badge-pending">
                      <AlertTriangle size={12} /> Awaiting Founder
                    </span>
                  )}
                </div>

                <h4 className="deck-decision-title">{item.title}</h4>
                {item.question ? <p className="deck-decision-summary">{item.question}</p> : null}
                {item.context ? <p className="deck-decision-summary" style={{ fontStyle: 'italic' }}>{item.context}</p> : null}

                {answered && item.answer ? (
                  <div className="deck-decision-answer-record">
                    <div className="deck-answer-row">
                      <strong>Choice / Option:</strong> <span>{item.answer.choice ?? item.answer.option ?? 'Answered'}</span>
                    </div>
                    {item.answer.note ? (
                      <div className="deck-answer-row">
                        <strong>Reason / Note:</strong> <span>{item.answer.note}</span>
                      </div>
                    ) : null}
                    <div className="deck-answer-sub">
                      Recorded on {new Date(item.answer.ts).toLocaleString()}
                    </div>
                  </div>
                ) : null}

                {!answered && !isAnswering ? (
                  <div className="deck-decision-actions">
                    <button
                      type="button"
                      className="deck-btn-action"
                      onClick={() => handleStartAnswer(item)}
                      disabled={demo}
                    >
                      <FileCheck2 size={13} /> Record Founder Answer
                    </button>
                  </div>
                ) : null}

                {isAnswering ? (
                  <div className="deck-decision-form">
                    <label className="deck-form-label">
                      Select Choice
                      <div className="deck-choice-options">
                        {options.map((opt) => (
                          <button
                            key={opt}
                            type="button"
                            className={`deck-choice-pill ${selectedChoice === opt ? 'is-selected' : ''}`}
                            onClick={() => setSelectedChoice(opt)}
                          >
                            {opt}
                          </button>
                        ))}
                      </div>
                    </label>

                    <label className="deck-form-label">
                      Reasoning / Guidance (Optional)
                      <textarea
                        className="deck-form-textarea"
                        rows={2}
                        placeholder="Context or instructions regarding this decision…"
                        value={reason}
                        onChange={(e) => setReason(e.target.value)}
                      />
                    </label>

                    <div className="deck-form-actions">
                      <button
                        type="button"
                        className="deck-btn-secondary"
                        onClick={handleCancelAnswer}
                        disabled={submitting}
                      >
                        Cancel
                      </button>
                      <button
                        type="button"
                        className="deck-btn-primary"
                        onClick={() => handleSubmitAnswer(item.id)}
                        disabled={submitting || !selectedChoice.trim()}
                      >
                        <Send size={13} /> {submitting ? 'Recording…' : 'Submit Answer'}
                      </button>
                    </div>
                  </div>
                ) : null}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

// ----------------------------------------------------------------------------
// 3. Runner Jobs & Live Log Viewer Section
// ----------------------------------------------------------------------------

function RunsSection({
  projectId,
  runs,
  isLoading,
}: {
  projectId: string | null;
  runs: TeamRun[];
  isLoading: boolean;
}) {
  const [selectedTaskId, setSelectedTaskId] = useState<string | null>(
    runs[0]?.task_id ?? null
  );
  const [autoTail, setAutoTail] = useState<boolean>(true);

  const selectedRun = runs.find((r) => r.task_id === selectedTaskId) ?? runs[0];
  const activeTaskId = selectedRun?.task_id ?? null;
  const isRunning = selectedRun?.status === 'running';

  const logQuery = useTeamRunLog(
    projectId,
    activeTaskId,
    isRunning && autoTail ? LOG_REFRESH_MS : false
  );

  return (
    <div className="deck-section-runs">
      <div className="deck-runs-split">
        <div className="deck-runs-sidebar">
          <div className="deck-subbar-title">Runner Jobs ({runs.length})</div>
          {isLoading ? (
            <div className="deck-state-box">Loading runs…</div>
          ) : runs.length === 0 ? (
            <div className="deck-state-box">No execution runs logged for this project.</div>
          ) : (
            <div className="deck-run-list" role="list">
              {runs.map((run) => {
                const isSelected = activeTaskId === run.task_id;
                return (
                  <button
                    key={run.task_id}
                    type="button"
                    className={`deck-run-item ${isSelected ? 'is-selected' : ''}`}
                    onClick={() => setSelectedTaskId(run.task_id)}
                  >
                    <div className="deck-run-item-top">
                      <span className={`deck-status-badge is-${run.status}`}>{run.status}</span>
                      <span className="deck-run-service">{run.engine ?? 'runner'}</span>
                    </div>
                    <div className="deck-run-task-id">{run.task_id}</div>
                    {run.started_at ? (
                      <div className="deck-run-time">
                        {new Date(run.started_at).toLocaleTimeString([], {
                          hour: '2-digit',
                          minute: '2-digit',
                        })}
                      </div>
                    ) : null}
                  </button>
                );
              })}
            </div>
          )}
        </div>

        <div className="deck-runs-viewer">
          {activeTaskId ? (
            <>
              <div className="deck-viewer-header">
                <span className="deck-viewer-title">
                  <Terminal size={14} /> Execution Console · {activeTaskId}
                </span>
                <div className="deck-viewer-controls">
                  <button
                    type="button"
                    className={`deck-pill-btn ${autoTail ? 'is-active' : ''}`}
                    onClick={() => setAutoTail(!autoTail)}
                  >
                    <RefreshCw size={12} className={isRunning && autoTail ? 'spin' : ''} />
                    {autoTail ? 'Live tailing' : 'Paused'}
                  </button>
                </div>
              </div>
              <pre className="deck-terminal-output">
                {logQuery.isLoading
                  ? 'Fetching runner logs…'
                  : logQuery.data?.data?.text ||
                    (logQuery.data?.data?.lines ? logQuery.data.data.lines.join('\n') : '') ||
                    logQuery.data?.error ||
                    'No log lines output.'}
              </pre>
            </>
          ) : (
            <div className="deck-state-box">Select a runner job to inspect execution logs.</div>
          )}
        </div>
      </div>
    </div>
  );
}

// ----------------------------------------------------------------------------
// 4. Budgets & Usage Section
// ----------------------------------------------------------------------------

function FeedError({ message, retry }: { message: string; retry: () => void }) {
  return <div className="deck-state-box" role="alert"><p>{message}. Recorded activity is unknown.</p><button className="deck-btn-secondary" onClick={retry}>Retry feed</button></div>;
}

function BudgetsSection({ projectId, demo }: { projectId: string | null; demo: boolean }) {
  const budgetsQuery = useTeamBudgets(projectId, !demo);
  const usageQuery = useTeamUsage(projectId, !demo);
  if (demo) return <p className="deck-state-box">Connect your team to inspect recorded spend and daily limits.</p>;
  if (budgetsQuery.isLoading || usageQuery.isLoading) return <p className="deck-state-box">Loading budget and usage records…</p>;
  const budgets = budgetsQuery.data?.data;
  const usage = usageQuery.data?.data;
  if (budgetsQuery.data?.degraded || usageQuery.data?.degraded || budgets?.ok !== true || usage?.ok !== true) {
    return <FeedError message="Budget or usage feed unavailable" retry={() => { budgetsQuery.refetch(); usageQuery.refetch(); }} />;
  }
  const balance = projectId ? budgets.projects?.find((p) => p.project === projectId) : budgets.global;
  const totalTokens = (usage.input_tokens ?? 0) + (usage.output_tokens ?? 0) + (usage.cached_input_tokens ?? 0);
  const usd = (value: number | undefined) => value == null ? 'Unknown' : `$${value.toFixed(2)}`;
  return <div className="deck-section-budgets">
    <div className="deck-kpi-grid">
      <div className="deck-kpi-card"><span className="deck-kpi-label">DAILY LIMIT · USD</span><span className="deck-kpi-value">{usd(balance?.limit_usd)}</span><span className="deck-kpi-sub">{projectId ? 'Project allocation' : 'Company allocation'}</span></div>
      <div className="deck-kpi-card"><span className="deck-kpi-label">RECORDED SPEND</span><span className="deck-kpi-value">{usd(balance?.spent_usd ?? usage.known_cost_usd)}</span><span className="deck-kpi-sub">{totalTokens.toLocaleString()} reported tokens · {usage.runs ?? 'Unknown'} runs</span></div>
      <div className="deck-kpi-card"><span className="deck-kpi-label">REMAINING</span><span className="deck-kpi-value">{usd(balance?.remaining_usd)}</span><span className="deck-kpi-sub">{usd(balance?.reserved_usd)} reserved</span></div>
    </div>
    <p className="office-muted">{usage.unpriced_runs ?? 0} unpriced runs · {balance?.unknown_runs ?? 'Unknown'} unsettled runs. Known spend may be incomplete.</p>
    {balance ? <p className="office-muted">Budget day {balance.day} · Resets {new Date(balance.resets_at).toLocaleString('en-GB')}{balance.exhausted ? ' · Daily allocation exhausted' : ''}</p> : null}
  </div>;
}
