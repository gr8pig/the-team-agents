import assert from 'node:assert/strict';
import { describe, it } from 'node:test';
import { FLOORS, WORKERS, DESKS, ROOMS, SIMULATION_STEP, WALK_SPEED, advanceActors, findPath, initialActors, movementLabel, planMoves, restoreActors, saveActorPositions, tasksFor, walkable, workState, restorePreferences, defaultOfficePreferences, workerFor, officePath, blockedTaskAttention, type Actor, type MoveRequest } from './office-model.ts';

describe('office navigation and evidence', () => {
  it('places each worker on a registered floor and a distinct usable seat', () => {
    assert.equal(FLOORS.filter((f) => f.project === 'beacon').length, 2);
    for (const floor of FLOORS) {
      const workers = WORKERS.filter((w) => w.floor === floor.id);
      assert.equal(new Set(workers.map((w) => `${w.desk.x},${w.desk.y}`)).size, workers.length);
      for (const w of workers) assert.ok(walkable(w.desk), `${w.id} has a usable seat`);
    }
    assert.ok(WORKERS.every((w) => FLOORS.some((f) => f.id === w.floor)));
  });
  it('routes every worker to every room without crossing furniture', () => {
    for (const worker of WORKERS) for (const room of ROOMS) {
      const path = findPath(worker.desk, room.destination);
      assert.ok(path);
      let previous = worker.desk;
      for (const point of path) { assert.ok(walkable(point)); assert.equal(Math.abs(point.x - previous.x) + Math.abs(point.y - previous.y), 1); previous = point; }
      assert.deepEqual(previous, room.destination);
    }
    for (const desk of DESKS) assert.equal(findPath(WORKERS[0].desk, desk), null);
    assert.equal(findPath(WORKERS[0].desk, { x: -1, y: 1 }), null);
    assert.equal(findPath(WORKERS[0].desk, { x: 16, y: 1 }), null);
  });
  it('recovers broken browser saves and refuses out-of-bounds or furnished positions', () => {
    assert.deepEqual(restoreActors('broken'), initialActors());
    const worker = WORKERS[0];
    for (const position of [{ x: 999, y: 1 }, DESKS[0], { x: 1.2, y: 2 }, null]) assert.deepEqual(restoreActors(JSON.stringify({ [worker.id]: position }))[worker.id], initialActors()[worker.id]);
    assert.deepEqual(restoreActors(JSON.stringify({ [worker.id]: { x: 8, y: 6 } }))[worker.id], { x: 8, y: 6, path: [], activity: 'In the office' });
  });
  it('attributes tasks to the correct worker and project', () => {
    const worker = WORKERS.find((w) => w.id === 'outreach:investor')!;
    const correct = { id: '1', assignee: 'investor', board: 'beacon' };
    assert.deepEqual(tasksFor(worker, [correct, { id: '2', assignee: 'investor', board: 'orbit' }, { id: '3', assignee: 'beacon', board: 'beacon' }]), [correct]);
  });
  it('uses recorded tasks and gateway state, never avatar motion, for work status', () => {
    assert.equal(workState([{ id: '1', status: 'blocked' }], { name: 'beacon', gateway_running: true }), 'Needs you');
    assert.equal(workState([{ id: '1', status: 'in_progress' }]), 'Working');
    assert.equal(workState([], { name: 'beacon', gateway_running: false }), 'Gateway offline');
    assert.equal(workState([], { name: 'beacon', gateway_running: true }), 'Available');
    assert.equal(workState([]), 'Unknown');
    assert.equal(workState([{ id: '1', status: 'running' }], undefined, true), 'Unknown');
  });
  it('keeps human input visible until resolved, excluding saved drafts and unknown feeds', () => {
    const waiting = { id: 'waiting', status: 'needs_human' };
    assert.equal(workState([waiting, { id: 'active', status: 'running' }]), 'Needs you');
    assert.equal(workState([{ ...waiting, status: 'blocked', is_draft: true }], { name: 'investor', gateway_running: true }), 'Available');
    assert.equal(workState([waiting], undefined, true), 'Unknown');
    assert.equal(workState([{ ...waiting, status: 'done' }], { name: 'investor', gateway_running: true }), 'Available');
  });
  it('restores and sanitizes user office preferences', () => {
    assert.deepEqual(restorePreferences(null), defaultOfficePreferences());
    assert.deepEqual(restorePreferences('invalid-json'), defaultOfficePreferences());
    const valid = JSON.stringify({
      floor: 'harbor',
      selectedWorker: 'harbor',
      night: true,
      paused: true,
      ambient: true,
      camera: { x: 50, y: -20, zoom: 1.5 },
      readingMode: 'rich',
      soundEnabled: true,
    });
    assert.deepEqual(restorePreferences(valid), {
      floor: 'harbor',
      selectedWorker: 'harbor',
      night: true,
      paused: true,
      ambient: true,
      camera: { x: 50, y: -20, zoom: 1.5 },
      readingMode: 'rich',
      soundEnabled: true,
    });
    // Corrupted fields fallback to defaults cleanly
    const invalid = JSON.stringify({
      floor: 'non-existent-floor',
      selectedWorker: 'nobody',
      camera: { zoom: 999 },
    });
    const sanitized = restorePreferences(invalid);
    assert.equal(sanitized.floor, 'beacon-outreach');
    assert.equal(sanitized.selectedWorker, 'outreach:prospector');
    assert.equal(sanitized.camera.zoom, 1.12);
  });
});

function command(actors: Record<string, Actor>, requests: MoveRequest[]): Record<string, Actor> {
  const result = planMoves(actors, requests);
  assert.ok(result.ok, result.ok ? undefined : result.error);
  return result.actors;
}

function assertClear(actors: Record<string, Actor>) {
  const occupied = new Set<string>();
  for (const w of WORKERS) {
    const a = actors[w.id];
    // Both ends of every in-flight edge must be open and exclusive.
    const points = new Map([
      [`${Math.floor(a.x)},${Math.floor(a.y)}`, { x: Math.floor(a.x), y: Math.floor(a.y) }],
      [`${Math.ceil(a.x)},${Math.ceil(a.y)}`, { x: Math.ceil(a.x), y: Math.ceil(a.y) }],
    ]);
    assert.ok(Number.isInteger(a.x) || Number.isInteger(a.y), `${w.id} stays on cardinal edges`);
    for (const [tile, p] of points) {
      assert.ok(walkable(p), `${w.id} never crosses furniture at ${tile}`);
      const key = `${w.floor}:${tile}`;
      assert.ok(!occupied.has(key), `${w.id} overlaps at ${key}`);
      occupied.add(key);
    }
  }
}

describe('office movement rules', () => {
  const id = 'harbor';
  it('rejects invalid path origins and finds shortest detours around blockers', () => {
    for (const start of [{ x: NaN, y: 2 }, { x: Infinity, y: 2 }, { x: -1, y: 2 }, { x: 1.5, y: 2 }, DESKS[0]]) {
      assert.equal(findPath(start, { x: 8, y: 5 }), null);
    }
    const start = { x: 7, y: 5 }, end = { x: 9, y: 5 };
    assert.equal(findPath(start, end)?.length, 2);
    assert.equal(findPath(start, end, new Set(['8,5']))?.length, 4);
    assert.equal(findPath(start, end, new Set(['9,5'])), null);
  });
  it('keeps speed constant across timer partitions and carries distance through turns', () => {
    let actors = initialActors();
    actors[id] = { x: 7, y: 5, path: [], activity: 'Exploring' };
    actors = command(actors, [{ id, target: { x: 10, y: 6 }, activity: 'Exploring' }]);
    const whole = advanceActors(actors, 1);
    let partitioned = actors;
    for (let i = 0; i < 100; i++) partitioned = advanceActors(partitioned, .01);
    assert.ok(Math.abs(whole[id].x - partitioned[id].x) < 1e-8);
    assert.ok(Math.abs(whole[id].y - partitioned[id].y) < 1e-8);
    assert.ok(Math.abs(whole[id].x - 7 + whole[id].y - 5 - WALK_SPEED) < 1e-8);
    const arrived = advanceActors(actors, 4 / WALK_SPEED);
    assert.deepEqual({ x: arrived[id].x, y: arrived[id].y, path: arrived[id].path }, { x: 10, y: 6, path: [] });
    assert.equal(advanceActors(actors, 0), actors);
    assert.equal(advanceActors(actors, NaN), actors);
  });
  it('finishes the current edge before accepting a new direction', () => {
    let actors = initialActors();
    actors[id] = { x: 3, y: 2, path: [], activity: 'Exploring' };
    actors = command(actors, [{ id, target: { x: 3, y: 4 }, activity: 'Exploring' }]);
    actors = advanceActors(actors, .2);
    assert.ok(Math.abs(actors[id].y - 2.5) < 1e-8);
    actors = command(actors, [{ id, target: { x: 4, y: 2 }, activity: 'At desk' }]);
    assert.deepEqual(actors[id].path[0], { x: 3, y: 3 });
    for (let i = 0; i < 100; i++) { actors = advanceActors(actors, SIMULATION_STEP); assertClear(actors); }
    assert.equal(actors[id].x, 4); assert.equal(actors[id].y, 2);
  });
  it('reserves destinations and keeps rejected commands unchanged', () => {
    const a = 'outreach:prospector', b = 'outreach:investor';
    const actors = command(initialActors(), [{ id: a, target: { x: 5, y: 9 }, activity: 'Coffee break' }]);
    const before = JSON.stringify(actors);
    assert.equal(planMoves(actors, [{ id: b, target: { x: 5, y: 9 }, activity: 'Coffee break' }]).ok, false);
    assert.equal(planMoves(actors, [{ id: b, target: WORKERS.find((w) => w.id === a)!.desk, activity: 'Exploring' }]).ok, false);
    assert.equal(JSON.stringify(actors), before);
    assert.equal(planMoves(actors, [{ id: 'missing', target: { x: 8, y: 6 }, activity: 'Exploring' }]).ok, false);
  });
  it('plans meetings atomically when the second destination is occupied', () => {
    const actors = initialActors();
    actors['outreach:crm'] = { x: 12, y: 4, path: [], activity: 'Exploring' };
    const before = JSON.stringify(actors);
    const requests = [
      { id: 'outreach:investor', target: { x: 11, y: 4 }, activity: 'Meeting' },
      { id: 'outreach:community', target: { x: 12, y: 4 }, activity: 'Meeting' },
    ];
    assert.equal(planMoves(actors, requests).ok, false);
    assert.equal(JSON.stringify(actors), before);
    assert.equal(planMoves(actors, requests.map((r) => ({ ...r, target: { x: 11, y: 4 } }))).ok, false);
  });
  it('resolves crossing routes without overlap or head-on swaps', () => {
    const a = 'outreach:prospector', b = 'outreach:investor';
    let actors = initialActors();
    actors[a] = { x: 7, y: 5, path: [], activity: 'Exploring' };
    actors[b] = { x: 9, y: 5, path: [], activity: 'Exploring' };
    actors = command(actors, [{ id: a, target: { x: 9, y: 5 }, activity: 'Exploring' }, { id: b, target: { x: 7, y: 5 }, activity: 'Exploring' }]);
    for (let i = 0; i < 300; i++) { actors = advanceActors(actors, SIMULATION_STEP); assertClear(actors); }
    assert.equal(actors[a].path.length, 0); assert.equal(actors[b].path.length, 0);
    assert.equal(actors[a].x, 9); assert.equal(actors[b].x, 7);
  });
  it('keeps floors independent and reports paused, waiting and arrived states', () => {
    const actors = command(initialActors(), [
      { id, target: { x: 5, y: 9 }, activity: 'Coffee break' },
      { id: 'outreach:investor', target: { x: 5, y: 9 }, activity: 'Coffee break' },
    ]);
    assert.equal(movementLabel(actors[id]), 'Walking…');
    assert.equal(movementLabel(actors[id], true), 'Paused');
    assert.equal(movementLabel({ ...actors[id], waiting: true }), 'Waiting for a clear path');
    assert.equal(movementLabel({ ...actors[id], path: [] }), 'Coffee break');
  });
  it('waits for a blocked passage and resumes when it clears', () => {
    const a = 'outreach:prospector', b = 'outreach:investor';
    let actors = initialActors();
    actors[a] = { x: 10, y: 4, path: [{ x: 11, y: 4 }], activity: 'Exploring' };
    actors[b] = { x: 11, y: 4, path: [], activity: 'Exploring' };
    actors = advanceActors(actors, SIMULATION_STEP);
    assert.equal(actors[a].x, 10);
    assert.equal(movementLabel(actors[a]), 'Waiting for a clear path');
    actors = command(actors, [{ id: b, target: { x: 11, y: 5 }, activity: 'Exploring' }]);
    for (let i = 0; i < 60; i++) { actors = advanceActors(actors, SIMULATION_STEP); assertClear(actors); }
    assert.equal(actors[a].x, 11);
    assert.equal(actors[a].path.length, 0);
    assert.equal(actors[a].waiting, false);
  });
  it('repairs overlapping saves and saves valid positions during motion', () => {
    const actors = restoreActors(JSON.stringify({ 'outreach:investor': { x: 1, y: 2 }, 'outreach:community': { x: 1, y: 2 } }));
    assertClear(actors);
    let moving = command(actors, [{ id, target: { x: 8, y: 6 }, activity: 'Exploring' }]);
    moving = advanceActors(moving, .2);
    const restored = restoreActors(saveActorPositions(moving));
    assertClear(restored);
    assert.equal(restored[id].path.length, 0);
  });
  it('preserves collision and furniture invariants under repeated mid-walk commands', () => {
    let actors = initialActors(), seed = 20261016;
    const random = () => { seed = (Math.imul(seed, 1664525) + 1013904223) >>> 0; return seed / 2 ** 32; };
    const workers = WORKERS.filter((w) => w.floor === 'beacon-outreach');
    for (let i = 0; i < 1200; i++) {
      if (i % 5 === 0) {
        const w = workers[Math.floor(random() * workers.length)];
        const result = planMoves(actors, [{ id: w.id, target: { x: Math.floor(random() * 16), y: Math.floor(random() * 12) }, activity: 'Exploring' }]);
        if (result.ok) actors = result.actors;
      }
      actors = advanceActors(actors, SIMULATION_STEP);
      assertClear(actors);
    }
  });
});

describe('finding people and waiting work', () => {
  it('maps a profile and project to the right desk', () => {
    assert.equal(workerFor('investor', 'beacon')?.id, 'outreach:investor');
    assert.equal(workerFor('outreach:crm')?.id, 'outreach:crm');
    assert.equal(workerFor('harbor', 'harbor')?.floor, 'harbor');
    assert.equal(workerFor('investor', 'orbit'), undefined);
    assert.equal(workerFor(null), undefined);
  });
  it('builds a link that selects floor, worker and panel', () => {
    assert.equal(officePath(workerFor('harbor')!, { tab: 'memory' }), '/office?floor=harbor&worker=harbor&tab=memory');
  });
  it('falls back to blocked tasks only, keeping the recorded reason', () => {
    const items = blockedTaskAttention([
      { id: 'a', board: 'beacon', assignee: 'investor', status: 'blocked', title: 'Brief', blocked_reason: 'Which report?' },
      { id: 'b', board: 'beacon', status: 'blocked', is_draft: true },
      { id: 'c', board: 'beacon', status: 'running' },
    ]);
    assert.deepEqual(items.map((i) => [i.id, i.detail, i.project]), [['task:beacon:a', 'Which report?', 'beacon']]);
  });
});
