import React, { useEffect, useRef, useState } from 'react';
import { Link, useLocation, useSearchParams } from 'react-router-dom';
import {
  ArrowDownLeft, ArrowUpRight, Building2, ChevronDown, ChevronLeft, ChevronRight, ChevronUp,
  Coffee, Crosshair, Focus, HelpCircle, MapPin, MessageCircle, Minus, Moon,
  MousePointer2, Move, Pause, Play, Plus, RotateCcw, Search, Sun, Users, Volume2, VolumeX, X,
} from 'lucide-react';
import { section, useTeamRoster, useTeamTasks, type TeamProfile, type TeamTask } from '../../team-api';
import { Sheet } from './common';
import { NewTaskSheet, type TaskDraft } from './new-task';
import { TaskDetailSheet } from './task-detail';
import { OfficeScene, Sprite } from './office-scene';
import { WorkerBriefing, WorkerMemory } from './office-memory';
import { ProjectDeck, type DeckTab } from './office-project-deck';
import { ExecutivePenthouse } from './office-executive';
import { OfficeIdeas } from './office-ideas';
import { OfficeMeetingsAndActions, OfficeWorkerChat, useReasoningStatus } from './office-chat';
import { AttentionButton, AttentionSheet, useAttention } from './office-attention';
import { WorkerRecall } from './office-recall';
import {
  FLOORS, WORKERS, ROOMS, PREFS_KEY, SIMULATION_STEP, advanceActors, initialActors, iso, restoreActors,
  movementLabel, needsHumanInput, planMoves, restorePreferences, roomAt, saveActorPositions, tasksFor, walkable, workState,
  type Actor, type Camera, type Floor, type Point,
} from './office-model';
import { initSoundPreference, playCoffee, playElevator, playTap, setSoundEnabled } from './office-sound';
import './office.css';

const SAVE_KEY = 'team-office-layout-v1';
const VIEW_KEY = 'team-office-view-v1';
const PANELS = ['work', 'briefing', 'memory', 'ideas'] as const;
type Panel = (typeof PANELS)[number];
type Area = 'team' | 'project' | 'collab' | 'ideas';
function restoreView(): { area: Area; panel: Panel; moving: boolean } {
  let saved: { area?: string; panel?: string; moving?: unknown } = {};
  try { saved = JSON.parse(localStorage.getItem(VIEW_KEY) ?? '{}') ?? {}; } catch { /* Start from defaults. */ }
  return {
    area: (['team', 'project', 'collab', 'ideas'] as const).find((a) => a === saved.area) ?? 'team',
    panel: PANELS.find((t) => t === saved.panel) ?? 'work',
    moving: saved.moving === true,
  };
}
const SAMPLE_TASKS: TeamTask[] = [
  { id: 'sample-1', board: 'harbor', project: 'harbor', assignee: 'harbor', title: 'Refine the maintenance dashboard', status: 'running' },
  { id: 'sample-2', board: 'beacon', project: 'beacon', assignee: 'beacon', title: 'Review the latest benchmark results', status: 'blocked' },
  { id: 'sample-3', board: 'orbit', project: 'orbit', assignee: 'orbit', title: 'Polish the assistant overlay', status: 'running' },
  { id: 'sample-4', board: 'beacon', project: 'beacon', assignee: 'investor', title: 'Prepare the next partner briefing', status: 'running' },
  { id: 'sample-5', board: 'beacon', project: 'beacon', assignee: 'redteam', title: 'Check the source behind this claim', status: 'blocked' },
];

export function Page() {
  const [params, setParams] = useSearchParams();
  const demo = params.get('demo') === '1';
  const toggleDemo = () => setParams((p) => {
    const next = new URLSearchParams(p);
    if (demo) next.delete('demo'); else next.set('demo', '1');
    return next;
  });
  return demo ? (
    <Office demo tasks={SAMPLE_TASKS} profiles={WORKERS.map((w) => ({ name: w.outreach ?? w.id, gateway_running: true }))} boards={[]} unavailable={false} onToggleDemo={toggleDemo} />
  ) : (
    <ConnectedOffice onToggleDemo={toggleDemo} />
  );
}

function ConnectedOffice({ onToggleDemo }: { onToggleDemo: () => void }) {
  const roster = useTeamRoster(), taskQuery = useTeamTasks(null);
  const profiles = section<TeamProfile[]>(roster.data?.data?.profiles);
  const taskData = taskQuery.data?.data;
  const taskFailed = taskQuery.data?.degraded === true || (taskData as { ok?: boolean })?.ok === false;
  return (
    <Office
      demo={false}
      profiles={Array.isArray(profiles.data) ? profiles.data : []}
      tasks={taskFailed ? [] : taskData?.tasks ?? []}
      boards={taskData?.boards ?? []}
      unavailable={taskFailed}
      loading={roster.isLoading || taskQuery.isLoading}
      onToggleDemo={onToggleDemo}
    />
  );
}

function Office({ demo, profiles, tasks, boards, unavailable, loading = false, onToggleDemo }: { demo: boolean; profiles: TeamProfile[]; tasks: TeamTask[]; boards: string[]; unavailable: boolean; loading?: boolean; onToggleDemo: () => void }) {
  const [params, setParams] = useSearchParams();
  const location = useLocation();
  const initialView = useRef(restoreView()).current;
  const initialPrefs = useRef(restorePreferences(localStorage.getItem(PREFS_KEY))).current;

  // Hydrate floor and worker from URL query params first, then localStorage preferences, then fallbacks
  const urlFloor = params.get('floor');
  const initialFloor: Floor = urlFloor && FLOORS.some((f) => f.id === urlFloor)
    ? urlFloor
    : initialPrefs.floor;

  const urlWorker = params.get('worker');
  const initialWorker = urlWorker && WORKERS.some((w) => w.id === urlWorker && w.floor === initialFloor)
    ? urlWorker
    : (WORKERS.some((w) => w.id === initialPrefs.selectedWorker && w.floor === initialFloor)
      ? initialPrefs.selectedWorker
      : (WORKERS.find((w) => w.floor === initialFloor)?.id ?? null));

  const [floor, setFloor] = useState<Floor>(initialFloor);
  const [selected, setSelected] = useState<string | null>(initialWorker);
  const [actors, setActors] = useState<Record<string, Actor>>(() => {
    try { return restoreActors(localStorage.getItem(SAVE_KEY)); } catch { return initialActors(); }
  });
  const actorsRef = useRef(actors); actorsRef.current = actors;
  const [room, setRoom] = useState<string | null>(null), [search, setSearch] = useState('');
  const [paused, setPaused] = useState(initialPrefs.paused);
  const [ambient, setAmbient] = useState(initialPrefs.ambient);
  const [night, setNight] = useState(initialPrefs.night);
  const [sound, setSound] = useState(initialPrefs.soundEnabled);
  const [moveMode, setMoveMode] = useState(false), [follow, setFollow] = useState(false);
  const [camera, setCamera] = useState<Camera>(initialPrefs.camera);
  const [notice, setNotice] = useState('Welcome to your office. Select a worker to get started.');
  const [events, setEvents] = useState<string[]>([]);
  const [tab, setTab] = useState<Panel>(initialView.panel);
  const [area, setArea] = useState<Area>(initialView.area);
  const [moving, setMoving] = useState(initialView.moving);
  const [inbox, setInbox] = useState(false);
  const fromInbox = useRef(false);
  const [deckTab, setDeckTab] = useState<DeckTab>('tasks');
  const [showDirectory, setShowDirectory] = useState(false);
  const [draft, setDraft] = useState<TaskDraft | undefined>();
  const [task, setTask] = useState<TeamTask | null>(null), [talk, setTalk] = useState(false);
  const [partner, setPartner] = useState('');
  const [showShortcuts, setShowShortcuts] = useState(false);

  const handleRoomClick = (id: string) => {
    setRoom((r) => {
      const nextRoom = r === id ? null : id;
      if (nextRoom === 'meeting') setDeckTab('decisions');
      else if (nextRoom === 'engineering') setDeckTab('tasks');
      else if (nextRoom === 'studio') setDeckTab('standup');
      else if (nextRoom === 'research') setDeckTab('runs');
      return nextRoom;
    });
  };

  const svg = useRef<SVGSVGElement>(null);
  const drag = useRef<{ x: number; y: number; moved: boolean } | null>(null);
  const touchRef = useRef<{ dist: number; zoom: number; lastTap: number }>({ dist: 0, zoom: 1.12, lastTap: 0 });

  const workers = WORKERS.filter((w) => w.floor === floor);
  const currentFloor = FLOORS.find((f) => f.id === floor) ?? FLOORS[0];
  const currentFloorIndex = FLOORS.findIndex((f) => f.id === floor);
  const worker = WORKERS.find((w) => w.id === selected);
  const workerTasks = worker ? tasksFor(worker, tasks) : [];
  const waitingTasks = unavailable ? [] : workerTasks.filter(needsHumanInput);
  const profileList = Array.isArray(profiles) ? profiles : [];
  const reasoning = useReasoningStatus(demo);
  const activeThinking = new Set((reasoning.data?.active ?? []).map((a) => a.profile));
  const states = Object.fromEntries(WORKERS.map((w) => {
    const base = workState(tasksFor(w, tasks), profileList.find((p) => p.name === (w.outreach ?? w.id)), unavailable);
    return [w.id, activeThinking.has(w.id) && base !== 'Needs you' ? 'Working' : base];
  }));
  const actor = worker ? actors[worker.id] : undefined;
  const filtered = workers.filter((w) => `${w.label} ${w.role}`.toLowerCase().includes(search.toLowerCase()) && (!room || roomAt(actors[w.id])?.id === room));

  // Initialize sound state
  useEffect(() => {
    initSoundPreference(sound);
  }, [sound]);

  const toggleSound = () => {
    const next = !sound;
    setSound(next);
    setSoundEnabled(next);
  };

  const updateUrlParams = (nextFloor: Floor, nextWorker: string | null) => {
    if (demo) return;
    setParams((prev) => {
      const next = new URLSearchParams(prev);
      if (nextFloor && nextFloor !== 'beacon-outreach') next.set('floor', nextFloor); else next.delete('floor');
      if (nextWorker && nextWorker !== 'outreach:prospector') next.set('worker', nextWorker); else next.delete('worker');
      return next;
    }, { replace: true });
  };

  const log = (message: string) => { setNotice(message); setEvents((old) => [message, ...old].slice(0, 8)); };

  const selectWorker = (id: string) => {
    setSelected(id);
    setMoveMode(false);
    setPartner('');
    playTap();
    const w = WORKERS.find((w) => w.id === id);
    setNotice(`${w?.label ?? id} selected. Choose an action in their panel.`);
    updateUrlParams(floor, id);
  };

  const interactWithWorker = (id: string) => {
    selectWorker(id);
    setTalk(true);
  };

  const selectPrevWorker = () => {
    if (!workers.length) return;
    const currentIndex = workers.findIndex((w) => w.id === selected);
    const prevIndex = currentIndex <= 0 ? workers.length - 1 : currentIndex - 1;
    selectWorker(workers[prevIndex].id);
  };

  const selectNextWorker = () => {
    if (!workers.length) return;
    const currentIndex = workers.findIndex((w) => w.id === selected);
    const nextIndex = currentIndex < 0 || currentIndex >= workers.length - 1 ? 0 : currentIndex + 1;
    selectWorker(workers[nextIndex].id);
  };

  useEffect(() => {
    const urlTarget = WORKERS.find((w) => w.id === params.get('worker'));
    const named = params.get('floor');
    const nextFloor = urlTarget?.floor ?? (named && FLOORS.some((f) => f.id === named) ? named : null);
    if (nextFloor && nextFloor !== floor) {
      setFloor(nextFloor);
      setSelected(urlTarget?.id ?? WORKERS.find((w) => w.floor === nextFloor)?.id ?? null);
      setRoom(null); setSearch(''); setMoveMode(false); resetCamera();
    } else if (urlTarget && urlTarget.id !== selected) {
      setSelected(urlTarget.id);
    }
    // One-shot instructions are consumed so a later click cannot replay them.
    const panel = PANELS.find((t) => t === params.get('tab'));
    const [board, id] = (params.get('task') ?? '').split(':');
    const talkTo = params.get('talk') === '1';
    if (panel) setTab(panel);
    if (board && id && !demo) setTask({ board, id });
    if (talkTo && !demo) setTalk(true);
    if (params.has('tab') || params.has('task') || params.has('talk')) {
      setParams((prev) => {
        const next = new URLSearchParams(prev);
        next.delete('tab'); next.delete('task'); next.delete('talk');
        return next;
      }, { replace: true });
    }
  }, [location.key]);

  useEffect(() => {
    try { localStorage.setItem(VIEW_KEY, JSON.stringify({ area, panel: tab, moving })); } catch { /* Storage may be disabled. */ }
  }, [area, tab, moving]);

  const moveWorker = (id: string, target: Point, activity: string) => {
    const result = planMoves(actorsRef.current, [{ id, target, activity }]);
    if (!result.ok) { setNotice(result.error); return false; }
    actorsRef.current = result.actors;
    setActors(result.actors);
    setMoveMode(false);
    playTap();
    return true;
  };

  const resetWorkerToDesk = (id: string) => {
    const w = WORKERS.find((item) => item.id === id);
    if (!w) return;
    if (moveWorker(id, w.desk, 'At desk')) log(`${w.label} is returning to their desk.${paused ? ' Movement is paused.' : ''}`);
  };

  useEffect(() => {
    if (paused) return;
    let last = performance.now(), accumulated = 0, frame: number;
    const resetClock = () => { last = performance.now(); accumulated = 0; };
    const animate = (now: number) => {
      // Returning from a hidden tab never fast-forwards the office.
      if (!document.hidden) accumulated += Math.min((now - last) / 1000, .2);
      last = now;
      const steps = Math.floor(accumulated / SIMULATION_STEP);
      if (steps) {
        accumulated -= steps * SIMULATION_STEP;
        setActors((old) => advanceActors(old, steps * SIMULATION_STEP));
      }
      frame = requestAnimationFrame(animate);
    };
    document.addEventListener('visibilitychange', resetClock);
    frame = requestAnimationFrame(animate);
    return () => { cancelAnimationFrame(frame); document.removeEventListener('visibilitychange', resetClock); };
  }, [paused]);

  // Periodic saves also run during long walks; the previous debounce could
  // postpone every save indefinitely while anyone on any floor was moving.
  useEffect(() => {
    const save = () => { try { localStorage.setItem(SAVE_KEY, saveActorPositions(actorsRef.current)); } catch { /* Storage may be disabled. */ } };
    const timer = setInterval(save, 500);
    window.addEventListener('pagehide', save);
    return () => { clearInterval(timer); window.removeEventListener('pagehide', save); save(); };
  }, []);

  // Persist office preferences immediately on discrete changes
  useEffect(() => {
    try {
      localStorage.setItem(PREFS_KEY, JSON.stringify({
        floor,
        selectedWorker: selected,
        night,
        paused,
        ambient,
        camera,
        soundEnabled: sound,
      }));
    } catch { /* Storage failures ignored */ }
  }, [floor, selected, night, paused, ambient, sound]);

  // Persist camera debounced during continuous panning/zooming
  useEffect(() => {
    const timer = setTimeout(() => {
      try {
        const existing = restorePreferences(localStorage.getItem(PREFS_KEY));
        localStorage.setItem(PREFS_KEY, JSON.stringify({ ...existing, camera }));
      } catch {}
    }, 400);
    return () => clearTimeout(timer);
  }, [camera]);

  useEffect(() => {
    if (!ambient || paused) return;
    const timer = setInterval(() => {
      const choices = WORKERS.filter((w) => w.floor === floor && w.id !== selected && !actorsRef.current[w.id].path.length);
      const w = choices[Math.floor(Math.random() * choices.length)];
      if (w) {
        const atDesk = actorsRef.current[w.id].activity === 'At desk';
        const result = planMoves(actorsRef.current, [{ id: w.id, target: atDesk ? { x: 5, y: 9 } : w.desk, activity: atDesk ? 'Coffee break' : 'At desk' }]);
        if (result.ok) { actorsRef.current = result.actors; setActors(result.actors); }
      }
    }, 12_000);
    return () => clearInterval(timer);
  }, [ambient, paused, floor, selected]);

  useEffect(() => {
    const el = svg.current;
    if (!el) return;
    const wheel = (e: WheelEvent) => { e.preventDefault(); setFollow(false); setCamera((c) => ({ ...c, zoom: Math.max(.65, Math.min(2.2, c.zoom - e.deltaY * .001)) })); };
    el.addEventListener('wheel', wheel, { passive: false });
    return () => el.removeEventListener('wheel', wheel);
  }, []);

  const setZoom = (by: number) => setCamera((c) => ({ ...c, zoom: Math.max(.65, Math.min(2.2, c.zoom + by)) }));
  const resetCamera = () => { setFollow(false); setCamera({ x: 0, y: 0, zoom: 1.12 }); };
  const focusPoint = follow && actor ? iso({ x: actor.x + .5, y: actor.y + .5 }) : { x: 600, y: 380 };

  const changeFloor = (value: Floor) => {
    const target = FLOORS.find((f) => f.id === value);
    if (!target) return;
    setFloor(value);
    const nextWorker = WORKERS.find((w) => w.floor === value)?.id ?? null;
    setSelected(nextWorker);
    setRoom(null);
    setSearch('');
    setMoveMode(false);
    setPartner('');
    setTalk(false);
    resetCamera();
    playElevator();
    updateUrlParams(value, nextWorker);
  };

  const stepFloor = (delta: number) => {
    const nextIndex = currentFloorIndex + delta;
    if (nextIndex >= 0 && nextIndex < FLOORS.length) {
      changeFloor(FLOORS[nextIndex].id);
    }
  };

  const go = (target: Point, activity: string) => {
    if (worker && moveWorker(worker.id, target, activity)) {
      if (activity === 'Coffee break') playCoffee();
      log(`${worker.label} · ${activity.toLowerCase()}.${paused ? ' Movement is paused; resume to continue.' : ''}`);
    }
  };

  const meet = () => {
    if (!worker || !partner) return;
    const other = WORKERS.find((w) => w.id === partner);
    if (!other || other.floor !== floor || other.id === worker.id) return;
    const result = planMoves(actorsRef.current, [
      { id: worker.id, target: { x: 11, y: 4 }, activity: `Meeting with ${other.label}` },
      { id: other.id, target: { x: 12, y: 4 }, activity: `Meeting with ${worker.label}` },
    ]);
    if (!result.ok) { setNotice(result.error); return; }
    actorsRef.current = result.actors;
    setActors(result.actors); setMoveMode(false); playTap();
    log(`${worker.label} and ${other.label} are heading to the boardroom.${paused ? ' Movement is paused.' : ''} Visual meeting only; no agent job started.`);
  };

  // Keyboard shortcuts listener
  useEffect(() => {
    const handleKey = (e: KeyboardEvent) => {
      const tag = (e.target as HTMLElement)?.tagName;
      if (['INPUT', 'SELECT', 'TEXTAREA'].includes(tag) || (e.target as HTMLElement)?.isContentEditable) return;
      if ((tag === 'BUTTON' || tag === 'A') && (e.key === ' ' || e.key === 'Enter')) return;
      if (e.defaultPrevented || e.ctrlKey || e.metaKey || e.altKey || e.repeat) return;
      if (document.querySelector('dialog:not([aria-label="Keyboard shortcuts"]), [role="dialog"]:not([aria-label="Keyboard shortcuts"])')) return;

      if (e.key === ' ' || e.code === 'Space') {
        e.preventDefault(); setPaused((p) => !p); playTap();
      } else if (e.key === 'i' || e.key === 'I') {
        setInbox(true); playTap();
      } else if (e.key === 'm' || e.key === 'M') {
        setMoveMode((m) => !m); playTap();
      } else if (e.key === 'f' || e.key === 'F') {
        setFollow((f) => !f); playTap();
      } else if (e.key === 'n' || e.key === 'N') {
        setNight((n) => !n); playTap();
      } else if (e.key === 'r' || e.key === 'R') {
        setActors(initialActors()); log('Everyone is back at their desk.'); playTap();
      } else if (e.key === '[') {
        stepFloor(-1);
      } else if (e.key === ']') {
        stepFloor(1);
      } else if (e.key === '?' || (e.shiftKey && e.key === '/')) {
        setShowShortcuts((s) => !s); playTap();
      }
    };
    window.addEventListener('keydown', handleKey);
    return () => window.removeEventListener('keydown', handleKey);
  }, [currentFloorIndex, selected, demo]);

  // Touch gesture handlers for mobile
  const onTouchStart = (e: React.TouchEvent<SVGSVGElement>) => {
    if (e.touches.length === 2) {
      const dist = Math.hypot(e.touches[0].clientX - e.touches[1].clientX, e.touches[0].clientY - e.touches[1].clientY);
      touchRef.current.dist = dist;
      touchRef.current.zoom = camera.zoom;
    } else if (e.touches.length === 1) {
      const now = Date.now();
      if (now - touchRef.current.lastTap < 300) {
        resetCamera();
        playTap();
      }
      touchRef.current.lastTap = now;
    }
  };

  const onTouchMove = (e: React.TouchEvent<SVGSVGElement>) => {
    if (e.touches.length === 2 && touchRef.current.dist > 0) {
      const dist = Math.hypot(e.touches[0].clientX - e.touches[1].clientX, e.touches[0].clientY - e.touches[1].clientY);
      const ratio = dist / touchRef.current.dist;
      setCamera((c) => ({ ...c, zoom: Math.max(0.65, Math.min(2.2, touchRef.current.zoom * ratio)) }));
    }
  };

  const attention = useAttention(demo, unavailable ? [] : tasks);
  const goToWorker = (target: (typeof WORKERS)[number]) => {
    if (target.floor !== floor) changeFloor(target.floor);
    setSelected(target.id);
    updateUrlParams(target.floor, target.id);
    setInbox(false);
    svg.current?.scrollIntoView({ block: 'center', behavior: 'smooth' });
  };
  const openTaskRecord = (board: string, id: string) => setTask({ board, id });
  const floorProject = currentFloor.project;
  const suggestions = attention.items.filter((i) => i.kind === 'recommendation' && (!floorProject || i.project === floorProject)).length;
  const areas: { id: Area; label: string; count?: number }[] = [
    { id: 'team', label: 'Team', count: workers.length },
    { id: 'project', label: floor === 'chief-executive' ? 'Company' : 'Project' },
    ...(demo ? [] : [{ id: 'collab' as Area, label: 'Collaboration', count: suggestions || undefined }]),
    { id: 'ideas', label: 'Ideas' },
  ];
  const shownArea = areas.some((a) => a.id === area) ? area : 'team';

  const needsYouCount = workers.filter((w) => states[w.id] === 'Needs you').length;
  const workingCount = workers.filter((w) => states[w.id] === 'Working').length;

  return (
    <section className={`office ${night ? 'office-night' : ''} ${paused ? 'office-paused' : ''}`} aria-label="Isometric team office">
      <header className="office-heading">
        <div>
          <div className="office-kicker"><span className="office-logo"><Building2 size={12} /></span> THE TEAM / YOUR WORKPLACE</div>
          <h1>The office<span>.</span></h1>
          <p>Your team, with a little more room to move.</p>
        </div>
        <div className="office-heading-actions">
          <span className={`office-connection ${demo || unavailable ? 'is-sample' : ''}`}><i />{demo ? 'Sample office' : loading ? 'Connecting…' : unavailable ? 'Live data unavailable' : 'Connected to your team'}</span>
          <AttentionButton items={attention.items} unknown={unavailable} onOpen={() => setInbox(true)} />
          <button className="office-button" onClick={() => { changeFloor('chief-executive'); setArea('project'); }}><Building2 size={13} /> Company overview</button>
          <button className="office-button" onClick={onToggleDemo}>{demo ? 'Connect my team' : 'Preview sample office'}<ArrowUpRight size={13} /></button>
        </div>
      </header>

      <div className="office-building-bar">
        <div className="office-elevator">
          <button type="button" className="office-elevator-step" aria-label="Previous floor" title="Previous floor" disabled={currentFloorIndex <= 0} onClick={() => stepFloor(-1)}><ChevronDown size={14} /></button>
          <span><Building2 size={15} /><b>{String(currentFloor.level).padStart(2, '0')}</b></span>
          <select aria-label="Office floor" value={floor} onChange={(e) => changeFloor(e.target.value)}>
            {FLOORS.map((f) => <option key={f.id} value={f.id}>{String(f.level).padStart(2, '0')} · {f.name}</option>)}
          </select>
          <button type="button" className="office-elevator-step" aria-label="Next floor" title="Next floor" disabled={currentFloorIndex >= FLOORS.length - 1} onClick={() => stepFloor(1)}><ChevronUp size={14} /></button>
          <span className="office-elevator-count">{FLOORS.length} floors</span>
          <button
            type="button"
            className="office-elevator-dir-btn"
            onClick={() => setShowDirectory(true)}
            title="Open the building directory"
          >
            <Building2 size={13} /> Directory
          </button>
        </div>
        <div className="office-stat">
          <Users size={14} /><b>{workers.length}</b> workers
          <span />
          <i className="office-dot needs-you" /><b>{needsYouCount}</b> need you
          {workingCount > 0 ? <><span /><i className="office-dot working" /><b>{workingCount}</b> working</> : null}
        </div>
      </div>

      {!demo && unavailable && !loading ? (
        <div className="office-data-note">The roster or task feed could not be read. Worker activity is unknown. You can still explore the office or switch to sample data.</div>
      ) : null}

      <div className="office-layout">
        <div className="office-game">
          <div className="office-scene-toolbar">
            <div className="office-scene-title">
              <span>FLOOR {String(currentFloor.level).padStart(2, '0')}</span>
              <strong>{room ? ROOMS.find((r) => r.id === room)?.label : currentFloor.name}</strong>
            </div>
            <div className="office-toolbar-buttons">
              <button aria-label={sound ? 'Mute office audio' : 'Enable office audio'} title={sound ? 'Mute audio' : 'Enable retro audio'} onClick={toggleSound}>
                {sound ? <Volume2 size={15} /> : <VolumeX size={15} />}
              </button>
              <button aria-label={night ? 'Day lighting' : 'Night lighting'} title="Change office lighting" onClick={() => setNight(!night)}>
                {night ? <Sun size={15} /> : <Moon size={15} />}
              </button>
              <button aria-label={paused ? 'Resume office animation' : 'Pause office animation'} title={paused ? 'Resume' : 'Pause'} onClick={() => setPaused(!paused)}>
                {paused ? <Play size={15} /> : <Pause size={15} />}
              </button>
              <button aria-label="Reset office layout" title="Return everyone to their desk" onClick={() => { setActors(initialActors()); log('Everyone is back at their desk.'); playTap(); }}>
                <RotateCcw size={15} />
              </button>
              <button aria-label="Keyboard shortcuts" title="Keyboard shortcuts (?)" onClick={() => setShowShortcuts(true)}>
                <HelpCircle size={15} />
              </button>
            </div>
          </div>

          <svg
            ref={svg}
            className={`office-world ${moveMode ? 'is-moving' : ''}`}
            viewBox="0 0 1200 780"
            aria-label="Office floor. Select workers, drag to pan, or use arrow keys to pan."
            tabIndex={0}
            onTouchStart={onTouchStart}
            onTouchMove={onTouchMove}
            onPointerDown={(e) => {
              if ((e.target as Element).closest('[data-worker]')) return;
              drag.current = { x: e.clientX, y: e.clientY, moved: false };
            }}
            onPointerMove={(e) => {
              const d = drag.current;
              if (!d) return;
              const dx = e.clientX - d.x, dy = e.clientY - d.y;
              if (Math.abs(dx) + Math.abs(dy) < 4 && !d.moved) return;
              d.moved = true;
              svg.current?.setPointerCapture(e.pointerId);
              setFollow(false);
              const scale = 1200 / (svg.current?.getBoundingClientRect().width ?? 1200);
              setCamera((c) => ({ ...c, x: c.x + dx * scale, y: c.y + dy * scale }));
              d.x = e.clientX;
              d.y = e.clientY;
            }}
            onPointerUp={() => { if (!drag.current?.moved) drag.current = null; }}
            onPointerCancel={() => { drag.current = null; }}
            onClickCapture={(e) => { if (drag.current?.moved) { e.stopPropagation(); drag.current = null; } }}
            onKeyDown={(e) => {
              const delta: Record<string, Point> = {
                ArrowLeft: { x: 40, y: 0 },
                ArrowRight: { x: -40, y: 0 },
                ArrowUp: { x: 0, y: 40 },
                ArrowDown: { x: 0, y: -40 },
              };
              if (delta[e.key]) {
                e.preventDefault();
                setFollow(false);
                setCamera((c) => ({ ...c, x: c.x + delta[e.key].x, y: c.y + delta[e.key].y }));
              }
              if (e.key === '+' || e.key === '=') setZoom(.15);
              if (e.key === '-') setZoom(-.15);
              if (e.key === 'Escape') setMoveMode(false);
            }}
          >
            <g transform={`translate(${600 + camera.x},${390 + camera.y}) scale(${camera.zoom}) translate(${-focusPoint.x},${-focusPoint.y})`}>
              <OfficeScene
                workers={workers}
                actors={actors}
                selected={selected}
                states={states}
                room={room}
                moveMode={moveMode}
                paused={paused}
                onSelect={interactWithWorker}
                onTile={(p) => {
                  if (worker && walkable(p)) go(p, 'Exploring');
                  else setNotice('Choose an open floor tile.');
                }}
                onRoom={handleRoomClick}
              />
            </g>
          </svg>

          <div className="office-scene-bottom">
            <span><MousePointer2 size={12} />{moveMode ? 'Click an open tile to move your worker' : 'Tap a worker to interact · ! needs your input'}</span>
            <div className="office-zoom">
              <button aria-label="Zoom out" onClick={() => setZoom(-.15)}><Minus size={14} /></button>
              <span>{Math.round(camera.zoom * 100)}%</span>
              <button aria-label="Zoom in" onClick={() => setZoom(.15)}><Plus size={14} /></button>
              <button aria-label="Fit office in view" onClick={resetCamera}><Focus size={14} /></button>
            </div>
          </div>
          <div className="office-room-nav" aria-label="Office rooms">
            {ROOMS.map((r) => (
              <button key={r.id} aria-pressed={room === r.id} onClick={() => handleRoomClick(r.id)}>
                <span style={{ background: r.color }} />{r.label}
              </button>
            ))}
          </div>
        </div>

        <aside className="office-inspector" aria-label="Selected worker">
          {worker && actor ? (
            <>
              <div className="office-worker-header">
                <div className="office-avatar" style={{ background: `${worker.color}22` }}>
                  <svg viewBox="-28 -68 56 78" aria-hidden="true"><Sprite color={worker.color} index={WORKERS.indexOf(worker)} /></svg>
                </div>
                <div>
                  <span className="office-kicker">YOUR WORKER</span>
                  <h2>{worker.label}</h2>
                  <span className={`office-state ${states[worker.id].toLowerCase().replaceAll(' ', '-')}`}><i />{states[worker.id]}</span>
                </div>
                <div className="office-worker-stepper">
                  <button type="button" aria-label="Previous worker" title="Previous worker on floor" onClick={selectPrevWorker}><ChevronLeft size={14} /></button>
                  <button type="button" aria-label="Next worker" title="Next worker on floor" onClick={selectNextWorker}><ChevronRight size={14} /></button>
                  <button className="office-icon-button" aria-label="Deselect worker" onClick={() => { setSelected(null); setFollow(false); setMoveMode(false); }}><X size={15} /></button>
                </div>
              </div>

              <p className="office-worker-role">{worker.role}</p>
              <div className="office-location">
                <MapPin size={13} />{roomAt(actor)?.label ?? 'Hallway'}
                <span>{movementLabel(actor, paused)}</span>
              </div>

              <div className="office-panel-tabs">
                {([['work', 'Work'], ['briefing', 'Briefing'], ['memory', 'Memory'], ['ideas', 'Ideas']] as const).map(([id, label]) => (
                  <button key={id} className={tab === id ? 'is-active' : ''} aria-pressed={tab === id} onClick={() => setTab(id)}>
                    {label}
                    {id === 'work' && workerTasks.length ? <b aria-hidden="true" className={waitingTasks.length ? 'is-urgent' : ''}>{workerTasks.length}</b> : null}
                  </button>
                ))}
              </div>

              {tab === 'memory' ? (
                <>
                  {demo ? null : <WorkerRecall key={`recall-${worker.id}`} profile={worker.id} label={worker.label} onOpenTask={openTaskRecord} />}
                  <WorkerMemory key={worker.id} profile={worker.id} demo={demo} />
                </>
              ) : tab === 'briefing' ? (
                <WorkerBriefing key={worker.id} profile={worker.id} demo={demo} />
              ) : tab === 'ideas' ? (
                <OfficeIdeas key={worker.id} profile={worker.id} demo={demo} />
              ) : (
                <>
                  {waitingTasks.length ? (
                    <section className="office-waiting" aria-label="Waiting on your answer">
                      <h3>Waiting on your answer</h3>
                      <p>{waitingTasks[0].blocked_reason || waitingTasks[0].title}</p>
                      <button type="button" className="office-primary" disabled={demo || !waitingTasks[0].board} onClick={() => setTask(waitingTasks[0])}>
                        Answer{waitingTasks.length > 1 ? ` (1 of ${waitingTasks.length})` : ''}<ChevronRight size={13} />
                      </button>
                    </section>
                  ) : null}

                  <div className="office-quick">
                    {demo ? (
                      <p className="office-muted">Sample data. Connect your team to plan tasks and talk to agents.</p>
                    ) : (
                      <>
                        <button className="office-button" onClick={() => setTalk(true)}>
                          <MessageCircle size={14} />Talk to {worker.label}
                        </button>
                        <button className={waitingTasks.length ? 'office-button' : 'office-primary'} onClick={() => setDraft({ project: worker.project ?? '', assignee: worker.outreach ?? worker.id })}>
                          <Plus size={14} />Plan a task
                        </button>
                      </>
                    )}
                  </div>

                  <section className="office-task-list" aria-label="Worker tasks">
                    <div className="office-section-title">
                      <h3>On their desk</h3>
                      <span>{workerTasks.length}</span>
                    </div>
                    {unavailable ? (
                      <p className="office-muted">Task activity is unavailable.</p>
                    ) : workerTasks.length ? (
                      [...workerTasks].sort((a, b) => Number(needsHumanInput(b)) - Number(needsHumanInput(a))).slice(0, 5).map((t) => (
                        <button className="office-task-row" key={`${t.board}:${t.id}`} disabled={demo || !t.board} onClick={() => setTask(t)}>
                          <i className={`office-dot ${needsHumanInput(t) ? 'needs-you' : ''}`} />
                          <span>
                            <strong>{t.title ?? t.id}</strong>
                            <small>{t.status?.replaceAll('_', ' ') ?? 'Unknown'}</small>
                          </span>
                          <ChevronRight size={13} />
                        </button>
                      ))
                    ) : (
                      <div className="office-empty-task">
                        <span>✦</span>
                        <p>A clear desk.<small>No tasks assigned in the current board feed.</small></p>
                      </div>
                    )}
                    {workerTasks.length > 5 ? <Link className="office-text-link" to="/tasks">{workerTasks.length - 5} more in the task plan</Link> : null}
                  </section>

                  <details className="office-move" open={moving} onToggle={(e) => setMoving(e.currentTarget.open)}>
                    <summary>Move around the office</summary>
                    <div className="office-worker-actions">
                      <button aria-pressed={moveMode} className={moveMode ? 'is-active' : ''} onClick={() => { setMoveMode(!moveMode); setNotice('Choose an open floor tile for your worker.'); playTap(); }}>
                        <Move size={15} />Move worker
                      </button>
                      <button aria-pressed={follow} className={follow ? 'is-active' : ''} onClick={() => { setFollow(!follow); setCamera((c) => ({ ...c, x: 0, y: 0 })); playTap(); }}>
                        <Crosshair size={15} />Follow
                      </button>
                      <button onClick={() => go({ x: 5, y: 9 }, 'Coffee break')}>
                        <Coffee size={15} />Coffee break
                      </button>
                      <button onClick={() => resetWorkerToDesk(worker.id)}>
                        <ArrowDownLeft size={15} />Back to desk
                      </button>
                    </div>

                    <div className="office-meeting">
                      <label htmlFor="office-meeting-partner">Bring a teammate together</label>
                      <div>
                        <select id="office-meeting-partner" value={partner} onChange={(e) => setPartner(e.target.value)}>
                          <option value="">Choose a worker…</option>
                          {workers.filter((w) => w.id !== worker.id).map((w) => <option key={w.id} value={w.id}>{w.label}</option>)}
                        </select>
                        <button className="office-button" disabled={!partner} onClick={meet}><Users size={14} />Meet</button>
                      </div>
                    </div>
                  </details>

                  {!demo && worker.project ? (
                    <Link className="office-text-link" to={`/projects/${encodeURIComponent(worker.project)}`}>
                      Open project work<ArrowUpRight size={13} />
                    </Link>
                  ) : null}
                </>
              )}
            </>
          ) : (
            <div className="office-no-selection">
              <MousePointer2 size={28} />
              <h2>Who shall we check in with?</h2>
              <p>Select someone in the office or in the team list below.</p>
            </div>
          )}
        </aside>
      </div>

      <div className="office-status-bar" role="status">
        <span className="office-status-icon">✦</span>
        <span>{notice}</span>
        <label>
          <input type="checkbox" checked={ambient} onChange={(e) => setAmbient(e.target.checked)} />
          Let workers wander
        </label>
      </div>

      <div className="office-areas" role="tablist" aria-label="Floor panels">
        {areas.map((a) => (
          <button key={a.id} type="button" role="tab" aria-selected={shownArea === a.id} onClick={() => setArea(a.id)}>
            {a.label}{a.count ? <b aria-hidden="true">{a.count}</b> : null}
          </button>
        ))}
      </div>

      <div hidden={shownArea !== 'team'}>
      <section className="office-roster" aria-label="Office workers">
        <header>
          <div>
            <span className="office-kicker">THE PEOPLE IN THIS PLACE</span>
            <h2>{room ? ROOMS.find((r) => r.id === room)?.label : 'Your team'}<small>{filtered.length}</small></h2>
          </div>
          <div className="office-roster-search">
            <Search size={14} />
            <input aria-label="Find an office worker" placeholder="Find a worker…" value={search} onChange={(e) => setSearch(e.target.value)} />
            {room ? <button aria-label="Show workers in all rooms" onClick={() => setRoom(null)}><X size={14} /></button> : null}
          </div>
        </header>
        <div className="office-roster-grid">
          {filtered.map((w) => (
            <button key={w.id} className={selected === w.id ? 'is-selected' : ''} onClick={() => interactWithWorker(w.id)} aria-pressed={selected === w.id}>
              <span className="office-roster-avatar" style={{ background: `${w.color}20`, color: w.color }}>{w.label.slice(0, 2).toUpperCase()}</span>
              <span><strong>{w.label}</strong><small>{states[w.id]}</small></span>
              <i className={`office-dot ${states[w.id] === 'Needs you' ? 'needs-you' : states[w.id] === 'Working' ? 'working' : ''}`} />
            </button>
          ))}
        </div>
        {!filtered.length ? <p className="office-muted">No workers match this search or room.</p> : null}
      </section>
      </div>

      <div hidden={shownArea !== 'project'}>
      {floor === 'chief-executive' ? (
        <ExecutivePenthouse
          demo={demo}
          tasks={tasks}
          profiles={profileList}
          onSelectFloor={(floorId) => changeFloor(floorId)}
          onSelectTask={demo ? undefined : (item) => setTask(item)}
          unavailable={unavailable}
          onNewDirective={demo ? undefined : (brief) => setDraft(brief)}
        />
      ) : (
        <ProjectDeck
          key={floor}
          floorId={floor}
          projectId={currentFloor.project ?? (floor.startsWith('beacon') ? 'beacon' : null)}
          projectName={currentFloor.name}
          floorLevel={currentFloor.level}
          demo={demo}
          activeTab={deckTab}
          onTabChange={(t) => setDeckTab(t)}
          onSelectTask={demo ? undefined : (t) => setTask(t)}
          onNewTask={demo ? undefined : () => setDraft({ project: currentFloor.project ?? 'beacon' })}
          sampleTasks={tasks}
        />
      )}
      </div>

      <div hidden={shownArea !== 'collab'}>
      <OfficeMeetingsAndActions
        key={`collab-${floor}`}
        projectId={currentFloor.project}
        demo={demo}
        onPlanTask={demo ? undefined : (d) => setDraft(d)}
        onMeetingStarted={(participants) => {
          const onFloor = participants.filter((id) => workers.some((w) => w.id === id));
          if (onFloor.length >= 2) {
            const seats = [{ x: 10, y: 4 }, { x: 13, y: 4 }, { x: 11, y: 4 }, { x: 12, y: 4 }];
            const res = planMoves(actorsRef.current, onFloor.slice(0, 4).map((id, i) => ({ id, target: seats[i], activity: 'In boardroom meeting' })));
            if (res.ok) setActors(res.actors);
          }
          log(`Started Claude Pro discussion with ${participants.join(' & ')}.`);
        }}
      />

      </div>

      <div hidden={shownArea !== 'ideas'}>
        <OfficeIdeasBoard key={`ideas-${floor}`} projectId={currentFloor.project} demo={demo} />
      </div>

      <footer className="office-footnote">
        <span><i />{demo ? 'Sample data' : 'Recorded tasks & gateway status'} · Visual movement stays in this browser</span>
        {events.length ? (
          <details>
            <summary>Office activity ({events.length})</summary>
            <ol>{events.map((event, i) => <li key={i}>{event}</li>)}</ol>
          </details>
        ) : (
          <span>Built for the way your team works.</span>
        )}
      </footer>

      {!demo ? (
        <NewTaskSheet
          key={draft ? `${draft.project}:${draft.assignee}` : 'none'}
          open={draft != null}
          onClose={() => setDraft(undefined)}
          boardOptions={boards}
          defaultBoard={draft?.project ?? worker?.project}
          initial={draft}
        />
      ) : null}
      {!demo && task ? (
        <TaskDetailSheet board={task.board ?? null} id={task.id} onClose={() => {
          setTask(null);
          void attention.refetch();
          // Answering from the queue returns to the queue, so the next item is one click away.
          if (fromInbox.current) { fromInbox.current = false; setInbox(true); }
        }} />
      ) : null}
      <Sheet open={talk && !demo && !!worker} title={`Talk to ${worker?.label}`} onClose={() => setTalk(false)}>
        {talk && worker && !demo ? (
          <div className="space-y-5">
            {waitingTasks.length ? (
              <section className="office-input-needed" aria-label="Waiting for your input">
                <h3><span aria-hidden="true">!</span> {worker.label} needs your input</h3>
                {waitingTasks.map((item) => (
                  <article key={`${item.board}:${item.id}`}>
                    <strong>{item.title ?? item.id}</strong>
                    <p>{item.blocked_reason || 'This task is waiting for human input. Open it to review the instructions and latest activity.'}</p>
                    <button type="button" className="action-button" disabled={!item.board} onClick={() => { setTalk(false); setTask(item); }}>Review & respond<ChevronRight size={13} /></button>
                  </article>
                ))}
                <small>This stays visible until the recorded task is unblocked.</small>
              </section>
            ) : null}
            <div className="space-y-4">
              <OfficeWorkerChat
                key={worker.id}
                profile={worker.id}
                label={worker.label}
                project={worker.project}
                onPlanTask={(d) => {
                  setTalk(false);
                  setDraft(d);
                }}
              />
              <div className="office-briefing" style={{ padding: '8px 0' }}>
                {unavailable ? <p className="text-sm text-text-2">Task activity is unavailable.</p> : workerTasks.length ? (
                  <div className="grid gap-2" aria-label={`${worker.label} tasks`}>
                    {workerTasks.map((item) => <button key={`${item.board}:${item.id}`} type="button" className="action-button justify-between" disabled={!item.board} onClick={() => { setTalk(false); setTask(item); }}><span>{item.title ?? item.id}</span><ChevronRight size={13} /></button>)}
                  </div>
                ) : null}
                <div style={{ marginTop: 12, display: 'flex', gap: 10 }}>
                  <button
                    type="button"
                    className="action-button"
                    onClick={() => {
                      setTalk(false);
                      setDraft({ project: worker.project ?? '', assignee: worker.id });
                    }}
                  >
                    <Plus size={14} /> Assign task to {worker.label}
                  </button>
                </div>
              </div>
            </div>
          </div>
        ) : null}
      </Sheet>

      <AttentionSheet
        open={inbox}
        items={attention.items}
        partial={attention.partial}
        demo={demo}
        onClose={() => setInbox(false)}
        onOpenTask={(item) => { fromInbox.current = true; setInbox(false); setTask(item); }}
        onGoToWorker={goToWorker}
        onTalk={(target) => { goToWorker(target); setTalk(true); }}
        onPlanTask={(d) => { setInbox(false); setDraft(d); }}
        onChanged={() => void attention.refetch()}
      />

      <Sheet open={showDirectory} title={`Building Directory · ${FLOORS.length} Floors`} onClose={() => setShowDirectory(false)}>
        <div className="office-building-directory">
          <p className="office-muted" style={{ marginBottom: 12 }}>
            Jump directly to any project floor or executive command center:
          </p>
          {[...FLOORS].reverse().map((f) => {
            const isCurrent = f.id === floor;
            const floorWorkers = WORKERS.filter((w) => w.floor === f.id);
            const floorTasks = tasks.filter((t) => (t.project ?? t.board) === f.project);
            const blocked = floorTasks.filter(needsHumanInput).length;
            const running = floorTasks.filter((t) => t.status === 'running' || t.status === 'in_progress').length;

            return (
              <button
                key={f.id}
                type="button"
                className={`office-directory-floor-card ${isCurrent ? 'is-current' : ''}`}
                onClick={() => {
                  changeFloor(f.id);
                  setShowDirectory(false);
                }}
              >
                <div className="dir-floor-meta">
                  <span className="dir-floor-level">{f.level}</span>
                  <div className="dir-floor-names">
                    <strong>{f.name}</strong>
                    <span>{f.project ?? (f.id === 'chief-executive' ? 'Executive Penthouse' : 'Company Operations')}</span>
                  </div>
                </div>
                <div className="dir-floor-stats">
                  <span>{floorWorkers.length} workers</span>
                  {unavailable ? <span className="deck-status-badge">Unknown</span> : blocked > 0 ? (
                    <span className="deck-nav-badge is-warning">{blocked} blocked</span>
                  ) : running > 0 ? (
                    <span className="deck-status-badge is-running">{running} running</span>
                  ) : (
                    <span className="deck-status-badge">No active tasks</span>
                  )}
                </div>
              </button>
            );
          })}
        </div>
      </Sheet>

      <Sheet open={showShortcuts} title="Keyboard shortcuts" onClose={() => setShowShortcuts(false)}>
        <div className="office-shortcuts-modal">
          <p className="office-muted">Navigate and control the isometric office with quick keys:</p>
          <dl className="office-shortcuts-list">
            <div><dt><kbd>Space</kbd></dt><dd>Pause or resume animation</dd></div>
            <div><dt><kbd>I</kbd></dt><dd>Open everything waiting on you</dd></div>
            <div><dt><kbd>⌘K</kbd></dt><dd>Jump to a worker, floor or anything recorded</dd></div>
            <div><dt><kbd>M</kbd></dt><dd>Toggle worker move mode</dd></div>
            <div><dt><kbd>F</kbd></dt><dd>Toggle camera follow on selected worker</dd></div>
            <div><dt><kbd>N</kbd></dt><dd>Toggle day / night lighting</dd></div>
            <div><dt><kbd>R</kbd></dt><dd>Reset all workers to their desks</dd></div>
            <div><dt><kbd>[</kbd> / <kbd>]</kbd></dt><dd>Previous / next building floor</dd></div>
            <div><dt><kbd>+</kbd> / <kbd>-</kbd></dt><dd>Zoom camera in / out</dd></div>
            <div><dt><kbd>Arrow keys</kbd></dt><dd>Pan camera around floor</dd></div>
            <div><dt><kbd>Esc</kbd></dt><dd>Exit move mode or close sheets</dd></div>
          </dl>
        </div>
      </Sheet>
    </section>
  );
}

function OfficeIdeasBoard({ projectId, demo }: { projectId: string | null; demo: boolean }) {
  const [scope, setScope] = useState<'floor' | 'company'>(projectId ? 'floor' : 'company');
  if (!projectId) return <OfficeIdeas demo={demo} />;
  const project = scope === 'floor' ? projectId : undefined;
  return (
    <OfficeIdeas
      key={project ?? 'company'}
      demo={demo}
      project={project}
      scope={
        <div className="office-ideas-scope" role="group" aria-label="Idea scope">
          <button type="button" className="office-ideas-scope-btn" aria-pressed={scope === 'floor'} onClick={() => setScope('floor')}>This floor</button>
          <button type="button" className="office-ideas-scope-btn" aria-pressed={scope === 'company'} onClick={() => setScope('company')}>Across company</button>
        </div>
      }
    />
  );
}
