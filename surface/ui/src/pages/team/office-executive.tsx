import React, { useState } from 'react';
import { AlertTriangle, ArrowRight, Building, Layers, ListTodo, PlayCircle, Plus, Send, Sparkles, Users } from 'lucide-react';
import { PROJECTS, PROFILES } from '../../registry.generated';
import { FLOORS, WORKERS, type Floor } from './office-model';
import { type TeamTask, type TeamProfile } from '../../team-api';
import type { TaskDraft } from './new-task';

export interface ExecutivePenthouseProps {
  demo: boolean;
  tasks: TeamTask[];
  profiles: TeamProfile[];
  onSelectFloor: (floorId: Floor) => void;
  onSelectTask?: (task: TeamTask) => void;
  unavailable?: boolean;
  onNewDirective?: (draft: TaskDraft) => void;
}

export function ExecutivePenthouse({
  demo,
  tasks,
  profiles,
  onSelectFloor,
  onSelectTask,
  onNewDirective,
  unavailable = false,
}: ExecutivePenthouseProps) {
  const [filter, setFilter] = useState<'all' | 'attention' | 'active'>('all');
  const [directiveText, setDirectiveText] = useState('');
  const [targetProject, setTargetProject] = useState(PROJECTS[0]?.id ?? '');

  // Compute rollups
  const runningTasksCount = tasks.filter(
    (t) => t.status === 'running' || t.status === 'in_progress'
  ).length;
  const blockedTasksCount = tasks.filter(
    (t) => t.status === 'blocked' || t.status === 'needs_human'
  ).length;

  const handlePostDirective = (e: React.FormEvent) => {
    e.preventDefault();
    if (!directiveText.trim()) return;
    onNewDirective?.({
      project: targetProject,
      title: directiveText.trim().slice(0, 200),
      objective: directiveText.trim(),
      assignee: PROFILES.find((p) => p.project === targetProject)?.name,
    });
  };

  // Build matrix for all projects
  const matrix = PROJECTS.map((proj) => {
    const projTasks = tasks.filter((t) => (t.project ?? t.board) === proj.id);
    const projWorkers = WORKERS.filter((w) => w.project === proj.id);
    const assignedFloor = FLOORS.find((f) => f.project === proj.id) ?? FLOORS[0];

    const running = projTasks.filter(
      (t) => t.status === 'running' || t.status === 'in_progress'
    ).length;
    const blocked = projTasks.filter(
      (t) => t.status === 'blocked' || t.status === 'needs_human'
    ).length;

    let status: 'nominal' | 'running' | 'attention' | 'unknown' = unavailable ? 'unknown' : 'nominal';
    if (!unavailable && blocked > 0) status = 'attention';
    else if (!unavailable && running > 0) status = 'running';

    return {
      project: proj,
      floor: assignedFloor,
      workers: projWorkers,
      tasksCount: projTasks.length,
      running,
      blocked,
      completed: projTasks.filter((t) => ['done', 'completed'].includes(t.status ?? '')).length,
      status,
    };
  });

  const filteredMatrix = matrix.filter((row) => {
    if (filter === 'attention') return row.status === 'attention';
    if (filter === 'active') return row.status === 'running';
    return true;
  });

  return (
    <div className="office-executive-penthouse" role="region" aria-label="Executive Penthouse Command Center">
      {/* Top Banner */}
      <header className="exec-header">
        <div className="exec-header-left">
          <span className="exec-badge">
            <Sparkles size={12} /> FLOOR {FLOORS[FLOORS.length - 1].level} · EXECUTIVE PENTHOUSE
          </span>
          <h2 className="exec-title">Portfolio Operations & Command Center</h2>
          <p className="exec-subtitle">
            {PROJECTS.length} registered ventures across {FLOORS.length} floors. {demo ? 'Sample activity.' : 'Recorded team operations.'}
          </p>
        </div>
        <div className="exec-header-actions">
          {!demo && onNewDirective ? (
            <button
              type="button"
              className="exec-btn-primary"
              onClick={() => onNewDirective?.({ project: targetProject })}
            >
              <Plus size={14} /> Plan company directive
            </button>
          ) : null}
        </div>
      </header>

      {/* KPI Cards */}
      <section className="exec-kpis" aria-label="Company metrics">
        <div className="exec-kpi-card">
          <div className="exec-kpi-header">
            <span className="exec-kpi-label">TOTAL VENTURES</span>
            <Building size={14} className="exec-kpi-icon" />
          </div>
          <div className="exec-kpi-val">{PROJECTS.length}</div>
          <span className="exec-kpi-sub">Across {FLOORS.length} building floors</span>
        </div>

        <div className="exec-kpi-card">
          <div className="exec-kpi-header">
            <span className="exec-kpi-label">REPORTED ROSTER</span>
            <Users size={14} className="exec-kpi-icon" />
          </div>
          <div className="exec-kpi-val">{demo ? WORKERS.length : unavailable ? 'Unknown' : profiles.length}</div>
          <span className="exec-kpi-sub">Profiles in the roster feed</span>
        </div>

        <div className="exec-kpi-card">
          <div className="exec-kpi-header">
            <span className="exec-kpi-label">ACTIVE TASKS</span>
            <PlayCircle size={14} className="exec-kpi-icon is-running" />
          </div>
          <div className="exec-kpi-val is-running">{unavailable ? 'Unknown' : runningTasksCount}</div>
          <span className="exec-kpi-sub">Tasks marked running or in progress</span>
        </div>

        <div className="exec-kpi-card">
          <div className="exec-kpi-header">
            <span className="exec-kpi-label">NEEDS ATTENTION</span>
            <AlertTriangle size={14} className="exec-kpi-icon is-warning" />
          </div>
          <div className="exec-kpi-val is-warning">{unavailable ? 'Unknown' : blockedTasksCount}</div>
          <span className="exec-kpi-sub">Blocked or pending founder input</span>
        </div>
      </section>

      {/* 10-Project Matrix */}
      <section className="exec-matrix-wrap" aria-label="Projects matrix">
        <div className="exec-subbar">
          <h3 className="exec-section-title">
            <Layers size={16} /> Company Ventures Matrix
          </h3>
          <div className="exec-filter-group" role="group" aria-label="Venture filters">
            <button
              type="button"
              className={`exec-pill ${filter === 'all' ? 'is-active' : ''}`}
              onClick={() => setFilter('all')} aria-pressed={filter === 'all'}
            >
              All Projects ({matrix.length})
            </button>
            <button
              type="button"
              className={`exec-pill ${filter === 'attention' ? 'is-active' : ''}`}
              onClick={() => setFilter('attention')} aria-pressed={filter === 'attention'}
            >
              Needs Attention ({matrix.filter((m) => m.status === 'attention').length})
            </button>
            <button
              type="button"
              className={`exec-pill ${filter === 'active' ? 'is-active' : ''}`}
              onClick={() => setFilter('active')} aria-pressed={filter === 'active'}
            >
              Active Tasks ({matrix.filter((m) => m.status === 'running').length})
            </button>
          </div>
        </div>

        <div className="exec-matrix-grid">
          {filteredMatrix.map((row) => (
            <div key={row.project.id} className={`exec-card is-status-${row.status}`}>
              <div className="exec-card-header">
                <span className="exec-card-floor">
                  FL {row.floor.level} · {row.floor.name.split('·')[1]?.trim() ?? 'Ops'}
                </span>
                <span className={`exec-status-badge is-${row.status}`}>
                  {row.status === 'attention'
                    ? 'Attention'
                    : row.status === 'running'
                    ? 'Active'
                    : row.status === 'unknown' ? 'Unknown' : 'No active tasks'}
                </span>
              </div>

              <h4 className="exec-card-title">{row.project.name}</h4>
              <p className="exec-card-kind">
                {row.project.parent ? `Part of ${PROJECTS.find((p) => p.id === row.project.parent)?.name ?? row.project.parent}` : row.project.kind.replaceAll('-', ' ')} · {row.project.domains.length} domains
              </p>

              <div className="exec-card-stats">
                <div className="exec-stat-item">
                  <span className="exec-stat-num">{unavailable ? '—' : row.tasksCount}</span>
                  <span className="exec-stat-lbl">Tasks</span>
                </div>
                <div className="exec-stat-item">
                  <span className="exec-stat-num">{row.workers.length}</span>
                  <span className="exec-stat-lbl">Workers</span>
                </div>
                <div className="exec-stat-item">
                  <span className="exec-stat-num">{unavailable ? '—' : row.running}</span>
                  <span className="exec-stat-lbl">Active tasks</span>
                </div>
              </div>

              {!unavailable && row.tasksCount > 0 ? <div className="exec-completion"><progress aria-label={`${row.project.name} completed tasks`} value={row.completed} max={row.tasksCount} /><span>{row.completed}/{row.tasksCount} complete · {row.blocked} blocked</span></div> : null}
              <div className="exec-card-actions">
                {FLOORS.filter((f) => f.project === row.project.id).map((f) => <button key={f.id} type="button" className="exec-teleport-btn" onClick={() => onSelectFloor(f.id)} title={`Visit ${f.name}`}>Visit floor {f.level} <ArrowRight size={13} /></button>)}
              </div>
            </div>
          ))}
          {!filteredMatrix.length ? <p className="deck-state-box">No ventures match this filter.</p> : null}
        </div>
      </section>

      <section className="exec-directives-wrap" aria-label="Company attention queue">
        <h3 className="exec-section-title"><ListTodo size={16} /> Founder attention queue</h3>
        {unavailable ? <p className="office-muted">Task feed unavailable. The attention queue is unknown.</p> : tasks.filter((t) => ['blocked', 'needs_human'].includes(t.status ?? '')).length ?
          <div className="exec-attention-list">{tasks.filter((t) => ['blocked', 'needs_human'].includes(t.status ?? '')).map((t) => <button key={`${t.board}:${t.id}`} className="exec-attention-item" disabled={demo || !onSelectTask} onClick={() => onSelectTask?.(t)}><span><strong>{t.title}</strong><small>{PROJECTS.find((p) => p.id === (t.project ?? t.board))?.name ?? t.board} · {t.assignee ?? 'Unassigned'} · {t.id}</small></span><span className="exec-status-badge is-attention">{t.status}</span></button>)}</div>
          : <p className="office-muted">No tasks currently need founder input.</p>}
      </section>

      {/* Directives Dispatcher */}
      <section className="exec-directives-wrap">
        <p className="office-muted">{demo ? 'Connect your team to plan company directives.' : 'Prepare a project brief, then review its acceptance criteria, risk and budget before creating the task.'}</p>
        {!demo && onNewDirective ? <>
        <h3 className="exec-section-title">
          <Send size={16} /> Plan a company directive
        </h3>
        <form className="exec-directive-form" onSubmit={handlePostDirective}>
          <div className="exec-form-row">
            <label className="exec-label">
              Target Project Board
              <select
                className="exec-select"
                value={targetProject}
                onChange={(e) => setTargetProject(e.target.value)}
              >
                {PROJECTS.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name} ({p.id})
                  </option>
                ))}
              </select>
            </label>
            <label className="exec-label exec-flex-grow">
              Directive Instructions
              <input
                type="text"
                className="exec-input"
                placeholder="High-level goal or alignment order for the floor…"
                value={directiveText}
                onChange={(e) => setDirectiveText(e.target.value)}
              />
            </label>
            <button
              type="submit"
              className="exec-btn-submit"
              disabled={!directiveText.trim()}
            >
              <Send size={13} /> Review task brief
            </button>
          </div>
        </form>
        </> : null}
      </section>
    </div>
  );
}
