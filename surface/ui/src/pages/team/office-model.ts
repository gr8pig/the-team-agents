import { PROFILES, PROJECTS } from '../../registry.generated.ts';
import type { TeamProfile, TeamTask } from '../../team-api.ts';

export type Point = { x: number; y: number };
export type Floor = string;
/** The outreach desks; their office worker ids are `outreach:<role>`. */
export type OutreachRole = 'prospector' | 'outreach' | 'investor' | 'community' | 'redteam' | 'crm' | 'control';
export const FLOORS = [
  { id: 'beacon-outreach', name: 'Beacon · Outreach & relations', level: 1, project: 'beacon' },
  { id: 'beacon-core', name: 'Beacon · Core lab & operations', level: 2, project: 'beacon' },
  ...PROJECTS.filter((p) => p.id !== 'beacon').map((p, i) => ({ id: p.id, name: p.name, level: i + 3, project: p.id })),
  { id: 'chief-executive', name: 'Executive · Chief & operations', level: PROJECTS.length + 2, project: null },
];
export type Worker = { id: string; label: string; role: string; project: string | null; floor: Floor; color: string; desk: Point; outreach?: OutreachRole };
export type Actor = Point & { path: Point[]; activity: string; waiting?: boolean };
export const WALK_SPEED = 2.5; // Floor tiles per second, independent of rendering.
export const SIMULATION_STEP = 1 / 30;
export const WIDTH = 16;
export const HEIGHT = 12;
export const ROOMS = [
  { id: 'engineering', label: 'Engineering', subtitle: 'Build & ship', x: 0, y: 0, w: 7, h: 5, color: '#dddff0', destination: { x: 5, y: 4 } },
  { id: 'meeting', label: 'The boardroom', subtitle: 'Make a plan', x: 9, y: 0, w: 7, h: 5, color: '#d9e8e5', destination: { x: 11, y: 4 } },
  { id: 'studio', label: 'Studio & social', subtitle: 'A little room to think', x: 0, y: 7, w: 7, h: 5, color: '#eddfce', destination: { x: 5, y: 9 } },
  { id: 'research', label: 'Research lab', subtitle: 'Explore & verify', x: 9, y: 7, w: 7, h: 5, color: '#dce5ef', destination: { x: 12, y: 8 } },
];
export const DESKS = [{ x: 1, y: 1 }, { x: 4, y: 1 }, { x: 1, y: 3 }, { x: 4, y: 3 }, { x: 10, y: 7 }, { x: 13, y: 7 }, { x: 10, y: 9 }, { x: 13, y: 9 }, { x: 1, y: 7 }, { x: 4, y: 7 }];
const SEATS = [...DESKS.map((p) => ({ x: p.x, y: p.y + 1 })), { x: 10, y: 4 }, { x: 13, y: 4 }];
const COLORS = ['#a48cec', '#63bcb0', '#f1b96c', '#e88fa7', '#7fa9de', '#b8c76a', '#ba95da', '#e99d73', '#6cbbbb', '#d8b169', '#8b9adc', '#da8da1'];
const names: Record<string, string> = {
  'ops-readonly': 'Ops',
  'lumen': 'Lumen Lead', 'lumen-web': 'Web & CMS', 'lumen-marketing': 'Marketing', 'lumen-outreach': 'Outreach',
  'tidal': 'Tidal Lead', 'tidal-research': 'Signals', 'tidal-risk': 'Risk & Data',
  redteam: 'Red Team', crm: 'CRM',
};
const outreachRoles: OutreachRole[] = ['prospector', 'outreach', 'investor', 'community', 'redteam', 'crm', 'control'];
const floorSeatIndex = new Map<string, number>();
export const WORKERS: Worker[] = [
  ...PROFILES.map((p, i) => {
    const floor = p.project === 'beacon' || p.name === 'ops-readonly' ? 'beacon-core' : p.project ?? 'chief-executive';
    const seatIdx = floorSeatIndex.get(floor) ?? 0;
    floorSeatIndex.set(floor, seatIdx + 1);
    const desk = p.name === 'chief' ? SEATS[11] : SEATS[seatIdx % SEATS.length];
    return {
      id: p.name,
      label: names[p.name] ?? p.name.charAt(0).toUpperCase() + p.name.slice(1),
      role: p.role,
      project: p.project,
      floor,
      color: COLORS[i % COLORS.length],
      desk,
    };
  }),
  ...outreachRoles.map((role, i) => ({ id: `outreach:${role}`, label: names[role] ?? role.charAt(0).toUpperCase() + role.slice(1), role: `${names[role] ?? role.charAt(0).toUpperCase() + role.slice(1)} agent`, project: 'beacon', floor: 'beacon-outreach', color: COLORS[i], desk: SEATS[i], outreach: role })),
];

export function iso(p: Point, height = 0): Point { return { x: 580 + (p.x - p.y) * 32, y: 150 + (p.x + p.y) * 17 - height }; }
export function roomAt(p: Point) { return ROOMS.find((r) => p.x >= r.x && p.x < r.x + r.w && p.y >= r.y && p.y < r.y + r.h); }
const key = (p: Point) => `${p.x},${p.y}`;
const furniture = new Set([
  ...DESKS.flatMap((p) => [key(p), key({ x: p.x + 1, y: p.y })]),
  '12,1', '13,1', '12,2', '13,2', '12,3', '13,3', // meeting table
  '1,10', '2,10', '3,10', '5,10', '6,10', // sofa and coffee bar
  '0,0', '15,0', '0,11', '15,11', // planters
]);
export function walkable(p: Point): boolean { return Number.isInteger(p.x) && Number.isInteger(p.y) && p.x >= 0 && p.y >= 0 && p.x < WIDTH && p.y < HEIGHT && !furniture.has(key(p)); }

/** Four-direction paths keep avatars on the floor and out of furniture. */
export function findPath(start: Point, end: Point, blocked: ReadonlySet<string> = new Set()): Point[] | null {
  if (!walkable(start) || !walkable(end) || blocked.has(key(end))) return null;
  const origin = start;
  const queue = [origin];
  const parents = new Map<string, Point | null>([[key(origin), null]]);
  for (let i = 0; i < queue.length; i++) {
    const p = queue[i];
    if (key(p) === key(end)) {
      const path: Point[] = [];
      let current: Point | null = p;
      while (current && key(current) !== key(origin)) { path.unshift(current); current = parents.get(key(current)) ?? null; }
      return path;
    }
    for (const next of [{ x: p.x + 1, y: p.y }, { x: p.x, y: p.y + 1 }, { x: p.x - 1, y: p.y }, { x: p.x, y: p.y - 1 }]) {
      if (walkable(next) && !blocked.has(key(next)) && !parents.has(key(next))) { parents.set(key(next), p); queue.push(next); }
    }
  }
  return null;
}

// A moving worker owns both ends of its current edge until arrival. This also
// prevents two workers from swapping through each other in a narrow passage.
function occupiedTiles(actor: Actor): Point[] {
  return [{ x: Math.floor(actor.x), y: Math.floor(actor.y) }, { x: Math.ceil(actor.x), y: Math.ceil(actor.y) }];
}

function blockers(actors: Record<string, Actor>, id: string, requests: MoveRequest[] = []): Set<string> {
  const floor = WORKERS.find((w) => w.id === id)?.floor;
  const blocked = new Set<string>();
  for (const other of WORKERS) {
    if (other.id === id || other.floor !== floor) continue;
    const actor = actors[other.id];
    if (!actor) continue;
    const request = requests.find((r) => r.id === other.id);
    if (!request) for (const tile of occupiedTiles(actor)) blocked.add(key(tile));
    const goal = request?.target ?? actor.path.at(-1);
    if (goal) blocked.add(key(goal));
  }
  return blocked;
}

function routeActor(actor: Actor, target: Point, blocked: ReadonlySet<string>): Point[] | null {
  // Finish the current edge before turning: rounding a moving position can
  // otherwise create a diagonal through the corner of a desk.
  const inTransit = !Number.isInteger(actor.x) || !Number.isInteger(actor.y);
  const origin = inTransit ? actor.path[0] : actor;
  if (!origin) return null;
  const path = findPath(origin, target, blocked);
  return path && (inTransit ? [origin, ...path] : path);
}

export type MoveRequest = { id: string; target: Point; activity: string };

/** Plan the entire command before changing anyone, including two-person meetings. */
export function planMoves(actors: Record<string, Actor>, requests: MoveRequest[]): { ok: true; actors: Record<string, Actor> } | { ok: false; error: string } {
  const next = { ...actors }, destinations = new Set<string>(), ids = new Set<string>();
  for (const request of requests) {
    const worker = WORKERS.find((w) => w.id === request.id);
    if (!worker || !actors[request.id] || ids.has(request.id)) return { ok: false, error: 'Choose a worker on this floor.' };
    if (!walkable(request.target)) return { ok: false, error: 'Choose an open floor tile.' };
    const destination = `${worker.floor}:${key(request.target)}`;
    if (destinations.has(destination)) return { ok: false, error: 'Each worker needs their own destination.' };
    destinations.add(destination); ids.add(request.id);
  }
  for (const request of requests) {
    const path = routeActor(actors[request.id], request.target, blockers(actors, request.id, requests));
    if (!path) return { ok: false, error: 'That route or destination is occupied. Choose another open tile.' };
    next[request.id] = { ...actors[request.id], path, activity: request.activity, waiting: false };
  }
  return { ok: true, actors: next };
}

/** Pure simulation; callers supply elapsed simulation time, never wall-clock time. */
export function advanceActors(actors: Record<string, Actor>, seconds: number): Record<string, Actor> {
  if (!Number.isFinite(seconds) || seconds <= 0 || !Object.values(actors).some((a) => a.path.length)) return actors;
  const next = { ...actors };
  for (let remaining = seconds; remaining > 1e-9; remaining -= SIMULATION_STEP) {
    const distance = Math.min(remaining, SIMULATION_STEP) * WALK_SPEED;
    for (const worker of WORKERS) {
      let actor = next[worker.id];
      if (!actor?.path.length) continue;
      let travel = distance;
      while (travel > 1e-9 && actor.path.length) {
        const blocked = blockers(next, worker.id);
        if (blocked.has(key(actor.path[0]))) {
          const path = routeActor(actor, actor.path.at(-1)!, blocked);
          if (!path?.length || blocked.has(key(path[0]))) { actor = { ...actor, waiting: true }; break; }
          actor = { ...actor, path };
        }
        const target = actor.path[0], gap = Math.hypot(target.x - actor.x, target.y - actor.y);
        if (gap <= travel + 1e-9) {
          actor = { ...actor, ...target, path: actor.path.slice(1), waiting: false };
          travel -= gap;
        } else {
          actor = { ...actor, x: actor.x + (target.x - actor.x) / gap * travel, y: actor.y + (target.y - actor.y) / gap * travel, waiting: false };
          travel = 0;
        }
        next[worker.id] = actor;
      }
      next[worker.id] = actor;
    }
  }
  return next;
}

export function movementLabel(actor: Actor, paused = false): string {
  return !actor.path.length ? actor.activity : paused ? 'Paused' : actor.waiting ? 'Waiting for a clear path' : 'Walking…';
}

export function tasksFor(worker: Worker, tasks: TeamTask[]): TeamTask[] {
  return tasks.filter((t) => t.assignee === (worker.outreach ?? worker.id) && (!worker.project || (t.project ?? t.board) === worker.project));
}
export function needsHumanInput(task: TeamTask): boolean {
  return !task.is_draft && (task.status === 'blocked' || task.status === 'needs_human');
}
export function workState(tasks: TeamTask[], profile?: TeamProfile, unavailable = false): 'Needs you' | 'Working' | 'Available' | 'Gateway offline' | 'Unknown' {
  if (unavailable) return 'Unknown';
  if (tasks.some(needsHumanInput)) return 'Needs you';
  if (tasks.some((t) => t.status === 'running' || t.status === 'in_progress')) return 'Working';
  if (profile?.gateway_running === false) return 'Gateway offline';
  if (profile?.gateway_running === true) return 'Available';
  return 'Unknown';
}
export const initialActors = (): Record<string, Actor> => Object.fromEntries(WORKERS.map((w) => [w.id, { ...w.desk, path: [], activity: 'At desk' }]));

/** Layout is browser-local; never interpret an avatar position as execution state. */
export function restoreActors(value: string | null): Record<string, Actor> {
  const actors = initialActors();
  try {
    const saved = JSON.parse(value ?? '{}');
    const used = new Set<string>(), restored = new Set<string>();
    for (const w of WORKERS) {
      const position = saved?.[w.id], spot = position && `${w.floor}:${key(position)}`;
      if (position && walkable(position) && !used.has(spot)) {
        actors[w.id] = { x: position.x, y: position.y, path: [], activity: 'In the office' };
        used.add(spot); restored.add(w.id);
      }
    }
    for (const w of WORKERS) {
      if (restored.has(w.id)) continue;
      const tiles = Array.from({ length: WIDTH * HEIGHT }, (_, i) => ({ x: i % WIDTH, y: Math.floor(i / WIDTH) }))
        .filter((p) => walkable(p) && !used.has(`${w.floor}:${key(p)}`))
        .sort((a, b) => (Math.abs(a.x - w.desk.x) + Math.abs(a.y - w.desk.y)) - (Math.abs(b.x - w.desk.x) + Math.abs(b.y - w.desk.y)));
      const position = tiles[0];
      actors[w.id] = { ...position, path: [], activity: key(position) === key(w.desk) ? 'At desk' : 'In the office' };
      used.add(`${w.floor}:${key(position)}`);
    }
  } catch { /* A broken browser save returns to the default layout. */ }
  return actors;
}

export function saveActorPositions(actors: Record<string, Actor>): string {
  return JSON.stringify(Object.fromEntries(Object.entries(actors).map(([id, a]) => [id, { x: Math.round(a.x), y: Math.round(a.y) }])));
}

export type Camera = { x: number; y: number; zoom: number };

export interface OfficePreferences {
  floor: Floor;
  selectedWorker: string | null;
  night: boolean;
  paused: boolean;
  ambient: boolean;
  camera: Camera;
  readingMode: 'rich' | 'eli14';
  soundEnabled: boolean;
}

export const PREFS_KEY = 'team-office-prefs-v1';

export function defaultOfficePreferences(): OfficePreferences {
  return {
    floor: 'beacon-outreach',
    selectedWorker: 'outreach:prospector',
    night: false,
    paused: false,
    ambient: false,
    camera: { x: 0, y: 0, zoom: 1.12 },
    readingMode: 'eli14',
    soundEnabled: false,
  };
}

export function restorePreferences(value: string | null): OfficePreferences {
  const defaults = defaultOfficePreferences();
  if (!value) return defaults;
  try {
    const parsed = JSON.parse(value);
    if (!parsed || typeof parsed !== 'object') return defaults;
    const floor = FLOORS.some((f) => f.id === parsed.floor) ? parsed.floor : defaults.floor;
    const selectedWorker = parsed.selectedWorker === null || (typeof parsed.selectedWorker === 'string' && WORKERS.some((w) => w.id === parsed.selectedWorker))
      ? parsed.selectedWorker
      : defaults.selectedWorker;
    const night = typeof parsed.night === 'boolean' ? parsed.night : defaults.night;
    const paused = typeof parsed.paused === 'boolean' ? parsed.paused : defaults.paused;
    const ambient = typeof parsed.ambient === 'boolean' ? parsed.ambient : defaults.ambient;
    const readingMode = parsed.readingMode === 'rich' ? 'rich' : 'eli14';
    const soundEnabled = typeof parsed.soundEnabled === 'boolean' ? parsed.soundEnabled : defaults.soundEnabled;
    let camera = defaults.camera;
    if (parsed.camera && typeof parsed.camera === 'object') {
      const x = Number.isFinite(parsed.camera.x) ? parsed.camera.x : 0;
      const y = Number.isFinite(parsed.camera.y) ? parsed.camera.y : 0;
      const zoom = Number.isFinite(parsed.camera.zoom) && parsed.camera.zoom >= 0.5 && parsed.camera.zoom <= 3
        ? parsed.camera.zoom
        : 1.12;
      camera = { x, y, zoom };
    }
    return { floor, selectedWorker, night, paused, ambient, camera, readingMode, soundEnabled };
  } catch {
    return defaults;
  }
}

// ---- Finding people and what is waiting ------------------------------------

/** The desk that a record's `profile` (and project) belongs to, if anyone's. */
export function workerFor(profile?: string | null, project?: string | null): Worker | undefined {
  if (!profile) return undefined;
  return WORKERS.find((w) => w.id === profile)
    ?? WORKERS.find((w) => w.outreach === profile && (!project || w.project === project));
}

/** A link that opens the office already looking at the right thing. */
export function officePath(worker: Worker, extra: Record<string, string> = {}): string {
  return `/office?${new URLSearchParams({ floor: worker.floor, worker: worker.id, ...extra })}`;
}

export type AttentionItem = {
  id: string;
  kind: 'task' | 'decisions' | 'turn' | 'recommendation';
  title: string;
  detail?: string | null;
  project?: string | null;
  profile?: string | null;
  board?: string;
  task_id?: string;
  rec_id?: string;
  count?: number;
  at?: string | null;
};

/** Blocked tasks from the board feed: the queue when the office service has no better one. */
export function blockedTaskAttention(tasks: TeamTask[]): AttentionItem[] {
  return tasks.filter(needsHumanInput).map((t) => ({
    id: `task:${t.board}:${t.id}`, kind: 'task' as const, title: t.title ?? t.id,
    detail: t.blocked_reason || 'Waiting for your input.', project: t.project ?? t.board,
    profile: t.assignee, board: t.board ?? undefined, task_id: t.id,
  }));
}
