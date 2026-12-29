import React from 'react';
import { DESKS, HEIGHT, WIDTH, ROOMS, iso, movementLabel, roomAt, walkable, type Actor, type Point, type Worker } from './office-model';

const points = (list: Point[]) => list.map((p) => `${p.x},${p.y}`).join(' ');
function plane(x: number, y: number, w: number, d: number, z = 0) { return points([iso({ x, y }, z), iso({ x: x + w, y }, z), iso({ x: x + w, y: y + d }, z), iso({ x, y: y + d }, z)]); }

function Block({ x, y, w = 1, d = 1, z = 0, h = 20, top, left, right, stroke }: { x: number; y: number; w?: number; d?: number; z?: number; h?: number; top: string; left?: string; right?: string; stroke?: string }) {
  const a = iso({ x, y: y + d }, z + h), b = iso({ x: x + w, y: y + d }, z + h), c = iso({ x: x + w, y }, z + h);
  return <g stroke={stroke} strokeWidth=".6" strokeLinejoin="round"><polygon points={points([a, b, { ...b, y: b.y + h }, { ...a, y: a.y + h }])} fill={left ?? top} /><polygon points={points([b, c, { ...c, y: c.y + h }, { ...b, y: b.y + h }])} fill={right ?? left ?? top} /><polygon points={plane(x, y, w, d, z + h)} fill={top} /></g>;
}

function Desk({ x, y, index }: { x: number; y: number; index: number }) {
  const p = iso({ x: x + .65, y: y + .32 }, 49);
  return <g className="office-furniture" pointerEvents="none">
    <polygon points={plane(x - .12, y - .1, 2.1, 1.3)} fill="#27354b" opacity=".12" />
    <Block x={x + .1} y={y + .1} w={.15} d={.65} h={31} top="#677381" left="#697586" right="#465462" />
    <Block x={x + 1.65} y={y + .1} w={.15} d={.65} h={31} top="#677381" left="#697586" right="#465462" />
    <Block x={x} y={y} w={1.95} d={.85} z={31} h={6} top="#f3e8d7" left="#d6bfa4" right="#c2ab91" />
    <Block x={x + .72} y={y + .2} w={.38} d={.15} z={37} h={3} top="#455366" left="#354458" />
    <polygon points={`${p.x},${p.y - 24} ${p.x + 30},${p.y - 8} ${p.x + 30},${p.y + 13} ${p.x},${p.y - 3}`} fill="#3f4a60" stroke="#303c50" strokeWidth="2" />
    <polygon points={`${p.x + 3},${p.y - 19} ${p.x + 27},${p.y - 6} ${p.x + 27},${p.y + 8} ${p.x + 3},${p.y - 5}`} fill={index % 3 === 0 ? '#aaa0e0' : '#97c5ce'} className="office-screen" />
    <path d={`M${p.x + 7},${p.y - 10} l14,7 M${p.x + 7},${p.y - 5} l9,4`} stroke="#eef7fb" strokeWidth="1.5" opacity=".7" />
    <polygon points={plane(x + .65, y + .55, .8, .23, 38)} fill="#9ba9b6" />
    <Block x={x + 1.65} y={y + .5} w={.15} d={.15} z={37} h={8} top="#f8fafc" left="#dce3e9" />
    <Block x={x + .1} y={y + 1.12} w={.58} d={.55} z={12} h={8} top="#718094" left="#586477" right="#434f64" />
    <Block x={x + .05} y={y + 1.55} w={.68} d={.12} z={18} h={21} top="#8594a8" left="#65758b" right="#4c5c73" />
  </g>;
}

function Plant({ x, y, big = false }: { x: number; y: number; big?: boolean }) {
  const p = iso({ x: x + .5, y: y + .5 }, 17);
  return <g pointerEvents="none"><ellipse cx={p.x} cy={p.y + 20} rx="20" ry="8" fill="#33454b" opacity=".12" /><Block x={x + .15} y={y + .15} w={.6} d={.6} h={18} top="#eadfcf" left="#c8b8a1" right="#b3a78f" /><path d={`M${p.x},${p.y} v-${big ? 38 : 26}`} stroke="#677952" strokeWidth="3" />{[-1, 1, -1, 1, 0].map((dir, i) => <ellipse key={i} cx={p.x + dir * (i < 2 ? 11 : 8)} cy={p.y - 10 - i * 6} rx={big ? 13 : 9} ry={big ? 7 : 5} transform={`rotate(${dir * -35} ${p.x + dir * 9} ${p.y - 10 - i * 6})`} fill={i % 2 ? '#759c76' : '#4f8568'} />)}</g>;
}

function MeetingTable() {
  return <g pointerEvents="none"><polygon points={plane(11.8, .9, 2.5, 2.5)} fill="#334a4f" opacity=".13" />
    {[{ x: 11.4, y: 1.1 }, { x: 11.4, y: 2.4 }, { x: 14, y: 1.1 }, { x: 14, y: 2.4 }].map((p, i) => <Block key={i} {...p} w={.5} d={.6} z={10} h={12} top="#6c9292" left="#53767e" right="#40616b" />)}
    <Block x={12.4} y={1.3} w={.9} d={1.4} h={32} top="#8eaca5" left="#75988f" right="#64877f" />
    <Block x={12} y={1} w={2} d={2.6} z={32} h={6} top="#f0e3cb" left="#cbb798" right="#b49d7f" />
    <Block x={12.6} y={1.9} w={.65} d={.55} z={38} h={2} top="#edf5f3" left="#a8bebc" />
    <polygon points={plane(12.3, 1.25, .6, .35, 39)} fill="#bba5d8" /><Plant x={13.05} y={2.7} />
  </g>;
}

function Social() {
  return <g pointerEvents="none">
    <polygon points={plane(.7, 9.65, 3, 1.3)} fill="#c6a7a0" opacity=".45" />
    <Block x={1} y={10} w={2.7} d={.8} h={20} top="#d49b88" left="#b87f74" right="#a66965" />
    <Block x={1} y={10.65} w={2.7} d={.2} z={18} h={22} top="#edb7a0" left="#d29785" right="#a9756d" />
    {[1.1, 2, 2.9].map((x) => <Block key={x} x={x} y={10.12} w={.7} d={.48} z={20} h={3} top="#efb5a0" left="#dca38e" />)}
    <Block x={5} y={10} w={1.8} d={.7} h={35} top="#c2a78c" left="#a78e78" right="#957962" />
    <Block x={4.9} y={9.9} w={2} d={.9} z={35} h={4} top="#f3e7d7" left="#dcc5ad" right="#c6b297" />
    <Block x={5.6} y={10} w={.5} d={.45} z={39} h={20} top="#465466" left="#384454" right="#293744" />
    <Block x={5.68} y={9.95} w={.27} d={.14} z={43} h={6} top="#e2dccd" left="#eee8de" />
    <Plant x={6} y={10.15} />
  </g>;
}

const skin = ['#e8ba98', '#ba8265', '#f0cbb2', '#c6977d'];
const hair = ['#3e3440', '#5a4140', '#d6b377', '#3b4655'];
export function Sprite({ color, index = 0, moving = false }: { color: string; index?: number; moving?: boolean }) {
  return <g className={moving ? 'office-person is-walking' : 'office-person'}>
    <ellipse cy="2" rx="15" ry="7" fill="#27313f" opacity=".2" />
    <g className="office-person-body">
      <path className="office-leg-left" d="M-7,-14 L-7,-1 L-2,1 L0,-14" fill="#394052" /><path className="office-leg-right" d="M1,-14 L2,0 L8,2 L8,-15" fill="#4c5365" />
      <path d="M-8,0 l7,2 l-1,3 l-9,-2 Z M2,1 l7,1 l3,4 l-10,-1 Z" fill="#e9e8e2" />
      <path d="M-10,-32 Q0,-38 10,-31 L9,-14 Q0,-8 -9,-15 Z" fill={color} /><path d="M0,-34 L8,-31 L8,-15 L0,-12 Z" fill="#182439" opacity=".12" />
      <path d="M-9,-31 l-6,5 l1,13 l5,-1 l-1,-12 M9,-31 l6,6 l-1,13 l-5,-1 l1,-13" fill={color} />
      <path d="M-14,-15 l5,1 l-1,5 l-4,-1 Z M10,-14 l4,1 l-1,5 l-4,-1 Z" fill={skin[index % skin.length]} />
      <path d="M-4,-39 v6 q4,4 8,0 v-6" fill={skin[index % skin.length]} />
      <ellipse cx="0" cy="-45" rx="10" ry="12" fill={skin[index % skin.length]} />
      <path d={index % 3 === 0 ? 'M-10,-43 Q-15,-59 0,-59 Q13,-58 11,-42 L7,-46 L4,-53 L-6,-49 L-8,-40 Z' : 'M-10,-45 Q-13,-58 0,-59 Q14,-59 10,-45 L5,-48 L4,-52 L-5,-50 L-8,-41 Z'} fill={hair[index % hair.length]} />
      <path d="M2,-44 h2 M7,-43 h1" stroke="#554447" strokeWidth="1.5" strokeLinecap="round" />
    </g>
  </g>;
}

export function OfficeScene({ workers, actors, selected, states, moveMode, paused, room, onSelect, onTile, onRoom }: { workers: Worker[]; actors: Record<string, Actor>; selected: string | null; states: Record<string, string>; moveMode: boolean; paused: boolean; room: string | null; onSelect: (id: string) => void; onTile: (p: Point) => void; onRoom: (id: string) => void }) {
  const tiles = Array.from({ length: WIDTH * HEIGHT }, (_, i) => ({ x: i % WIDTH, y: Math.floor(i / WIDTH) }));
  const selectedActor = selected ? actors[selected] : null;
  const destination = selectedActor?.path.length ? selectedActor.path[selectedActor.path.length - 1] : null;
  const destPoint = destination ? iso({ x: destination.x + .5, y: destination.y + .5 }) : null;
  const props = [
    ...DESKS.map((p, i) => ({ depth: p.x + p.y + 1.2, key: `desk${i}`, element: <Desk {...p} index={i} /> })),
    ...[{ x: 0, y: 0 }, { x: 15, y: 0 }, { x: 0, y: 11 }, { x: 15, y: 11 }].map((p, i) => ({ depth: p.x + p.y, key: `plant${i}`, element: <Plant {...p} big /> })),
    { depth: 15, key: 'meeting', element: <MeetingTable /> }, { depth: 14, key: 'social', element: <Social /> },
    ...workers.map((w, index) => {
      const actor = actors[w.id] ?? { ...w.desk, path: [], activity: 'At desk' };
      const p = iso({ x: actor.x + .5, y: actor.y + .5 });
      const isSelected = selected === w.id;
      const status = states[w.id];
      const activityText = movementLabel(actor, paused);
      const showBubble = status !== 'Needs you' && (isSelected || actor.path.length > 0 || (actor.activity !== 'At desk' && actor.activity !== 'In the office'));
      const bubbleWidth = Math.max(54, activityText.length * 5.8 + 16);
      return { depth: actor.x + actor.y + 1.6, key: w.id, element: <g transform={`translate(${p.x},${p.y})`} className={`office-worker ${isSelected ? 'is-selected' : ''}`} role="button" tabIndex={0} aria-label={`Select ${w.label}`} aria-pressed={isSelected} data-worker={w.id} data-x={actor.x} data-y={actor.y}
        onClick={(e) => { e.stopPropagation(); onSelect(w.id); }} onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onSelect(w.id); } }}>
        <title>{w.label} · {status} · Tap to interact</title>
        <desc>{status === 'Needs you' ? 'Waiting for human input. Open this worker to review the blocker and respond.' : `${status}. Open this worker to interact.`}</desc>
        {/* Generous touch hit-target for mobile fingers */}
        <rect x="-26" y="-58" width="52" height="68" fill="transparent" pointerEvents="all" />
        <ellipse className="office-selection-ring" rx="24" ry="12" fill={isSelected ? '#a990ec' : 'transparent'} fillOpacity=".25" stroke={isSelected ? '#b49ef3' : 'transparent'} strokeWidth="2" />
        {/* Worker Status Beacon */}
        <g className="office-worker-beacon" transform="translate(0, -60)" pointerEvents="none">
          {status === 'Needs you' ? null : status === 'Working' ? (
            <g className="office-beacon-working">
              <circle r="6" fill="#818cf8" fillOpacity=".3" className="office-beacon-pulse" />
              <circle r="3" fill="#818cf8" stroke="#ffffff" strokeWidth="1" />
            </g>
          ) : (
            <circle r="2.5" fill={status === 'Available' ? '#34d399' : '#91a1b3'} opacity=".8" />
          )}
        </g>
        <Sprite color={w.color} index={index} moving={!!actor.path.length && !actor.waiting && !paused} />
        {showBubble ? (
          <g className="office-activity-bubble" transform="translate(0, -72)" pointerEvents="none">
            <rect x={-bubbleWidth / 2} y="-12" width={bubbleWidth} height="15" rx="7.5" fill="#1a2336" stroke="#907bb8" strokeWidth="1" filter="drop-shadow(0 2px 4px #00000040)" />
            <polygon points="-3,3 0,6 3,3" fill="#1a2336" />
            <text y="-2" textAnchor="middle" fill="#ece6f7" fontSize="8" fontWeight="600">{activityText}</text>
          </g>
        ) : null}
      </g> };
    }),
  ].sort((a, b) => a.depth - b.depth);
  return <g>
    <defs><filter id="office-shadow" x="-30%" y="-30%" width="170%" height="190%"><feGaussianBlur stdDeviation="18" /></filter><linearGradient id="office-wall" x1="0" y1="0" x2="0" y2="1"><stop stopColor="#e7eaf0" /><stop offset="1" stopColor="#cad3de" /></linearGradient></defs>
    <polygon points={plane(-.4, -.4, 17, 13)} fill="#050a15" transform="translate(0 50)" filter="url(#office-shadow)" opacity=".5" />
    <Block x={-.25} y={-.25} w={16.5} d={12.5} h={16} z={-16} top="#a7b1c3" left="#788398" right="#69788f" />
    {tiles.map((p) => {
      const r = roomAt(p);
      return <polygon key={`${p.x},${p.y}`} points={plane(p.x, p.y, 1, 1)} fill={room === r?.id ? '#d7c9f1' : r?.color ?? '#c7cbd8'} stroke="#fff" strokeOpacity=".13" strokeWidth=".7" className={moveMode && walkable(p) ? 'office-tile is-walkable' : 'office-tile'} data-tile={`${p.x},${p.y}`} onClick={(e) => { e.stopPropagation(); if (moveMode) onTile(p); else if (r) onRoom(r.id); }} />;
    })}
    {/* The rear walls are cut away at the front so every worker remains reachable. */}
    <Block x={-.2} y={-.2} w={16.4} d={.2} h={82} top="#f1f3f5" left="url(#office-wall)" right="#bdc8d5" />
    <Block x={-.2} y={0} w={.2} d={12.2} h={82} top="#f1f3f5" left="#bcc7d6" right="url(#office-wall)" />
    {[1, 4, 9, 12].map((x) => { const p = iso({ x, y: 0 }, 67); return <g key={x}><polygon points={`${p.x},${p.y} ${p.x + 69},${p.y + 37} ${p.x + 69},${p.y + 74} ${p.x},${p.y + 37}`} fill="#a8c7df" stroke="#f5f7f9" strokeWidth="4" /><path d={`M${p.x + 34},${p.y + 18} v37 M${p.x},${p.y + 18} l69,37`} stroke="#e5eef5" strokeWidth="2" /><polygon points={`${p.x + 3},${p.y + 35} ${p.x + 66},${p.y + 69} ${p.x + 25},${p.y + 115} ${p.x - 38},${p.y + 81}`} fill="#faf4d6" opacity=".16" /></g>; })}
    {ROOMS.map((r) => {
      const p = iso({ x: r.x + .8, y: r.y + .25 });
      const isCurrent = room === r.id;
      return (
        <g
          key={r.id}
          transform={`translate(${p.x},${p.y}) matrix(.89,.47,-.89,.47,0,0)`}
          className={`office-room-label ${isCurrent ? 'is-selected' : ''}`}
          role="button"
          tabIndex={0}
          cursor="pointer"
          onClick={(e) => {
            e.stopPropagation();
            onRoom(r.id);
          }}
          onKeyDown={(e) => {
            if (e.key === 'Enter' || e.key === ' ') {
              e.preventDefault();
              onRoom(r.id);
            }
          }}
        >
          <title>Click to open {r.label} operations hub ({r.subtitle})</title>
          <rect x="-4" y="-14" width="160" height="36" rx="4" fill={isCurrent ? '#ffffff22' : 'transparent'} />
          <text fill={isCurrent ? '#3b2d54' : '#5d6880'} fontSize="14" fontWeight="700" letterSpacing="1">{r.label.toUpperCase()}</text>
          <text y="17" fill={isCurrent ? '#5b4a78' : '#788095'} fontSize="11">{r.subtitle}</text>
        </g>
      );
    })}
    {selectedActor?.path.length ? <polyline points={points([{ x: selectedActor.x + .5, y: selectedActor.y + .5 }, ...selectedActor.path.map((p) => ({ x: p.x + .5, y: p.y + .5 }))].map((p) => iso(p)))} fill="none" stroke="#8a6ac5" strokeWidth="3" strokeDasharray="5 6" opacity=".8" pointerEvents="none" /> : null}
    {destPoint ? (
      <g className="office-destination-marker" transform={`translate(${destPoint.x},${destPoint.y})`} pointerEvents="none">
        <ellipse rx="14" ry="7" fill="#b99ef5" fillOpacity=".3" stroke="#8d6cc8" strokeWidth="1.5" />
        <circle cy="-12" r="4" fill="#a484e8" stroke="#ffffff" strokeWidth="1.5" />
        <path d="M0,0 L0,-8" stroke="#a484e8" strokeWidth="1.5" strokeDasharray="2 2" />
      </g>
    ) : null}
    {props.map((p) => <React.Fragment key={p.key}>{p.element}</React.Fragment>)}
    {/* Draw attention above furniture and other workers, even when unselected. */}
    {workers.filter((w) => states[w.id] === 'Needs you').map((w) => {
      const p = iso({ x: actors[w.id].x + .5, y: actors[w.id].y + .5 });
      return <g key={`attention-${w.id}`} transform={`translate(${p.x},${p.y - 78})`} className="office-attention-bubble" role="button" tabIndex={0} aria-label={`Respond to ${w.label}: needs your input`} data-worker-attention={w.id}
        onPointerDown={(e) => e.stopPropagation()} onClick={(e) => { e.stopPropagation(); onSelect(w.id); }} onKeyDown={(e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onSelect(w.id); } }}>
        <title>{w.label} needs your input · Tap to respond</title>
        <rect x="-52" y="-31" width="104" height="44" rx="12" fill="transparent" pointerEvents="all" />
        <path d="M-43,-25 H43 Q50,-25 50,-18 V-4 Q50,3 43,3 H7 L0,12 L-4,3 H-43 Q-50,3 -50,-4 V-18 Q-50,-25 -43,-25 Z" fill="#ffe2a6" stroke="#a66a20" strokeWidth="1.5" />
        <circle cx="-33" cy="-11" r="9" fill="#8a4c12" />
        <text x="-33" y="-6" textAnchor="middle" fill="#fff5d9" fontSize="15" fontWeight="800">!</text>
        <text x="10" y="-7" textAnchor="middle" fill="#62380e" fontSize="10" fontWeight="700">Needs you</text>
      </g>;
    })}
    {workers.map((w) => {
      const actor = actors[w.id] ?? w.desk, p = iso({ x: actor.x + .5, y: actor.y + .5 }), isSelected = selected === w.id;
      const status = states[w.id], color = status === 'Needs you' ? '#edba71' : status === 'Working' ? '#bca4ff' : status === 'Available' ? '#72c8ae' : '#91a1b3';
      return <g key={`label-${w.id}`} transform={`translate(${p.x},${p.y})`} pointerEvents="none" aria-hidden="true"><rect className="office-nameplate" x={-Math.max(32, w.label.length * 3.2 + 10)} y="12" width={Math.max(64, w.label.length * 6.4 + 20)} height="22" rx="7" fill={isSelected ? '#eee7ff' : '#293349'} stroke={isSelected ? '#c5b0ff' : '#47516a'} strokeWidth="1" /><circle cx={-Math.max(32, w.label.length * 3.2 + 10) + 10} cy="23" r="2.5" fill={color} /><text y="27" x="4" textAnchor="middle" fill={isSelected ? '#3f335d' : '#e6eaf3'} fontSize="10" fontWeight="600">{w.label}</text></g>;
    })}
    <g transform={`translate(${iso({ x: 10, y: 12 }, -25).x},${iso({ x: 10, y: 12 }, -25).y})`}><text fill="#91a0b9" fontSize="11" letterSpacing="4" transform="rotate(28)">THE TEAM · HEADQUARTERS</text></g>
  </g>;
}
