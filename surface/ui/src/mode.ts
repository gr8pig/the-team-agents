// Pure, JSX-free route -> surface-mode derivation.
//
// The badge in the header only makes a claim it can back up. The Team control plane
// shows real commits made by runners, so it is live. A project page is live only when
// the registry gives that project a runner account; a project that cannot execute
// anything, and any route the rules do not name, renders no badge at all (unknown).

export type SurfaceMode = 'live' | 'unknown';
export type BadgeTone = 'slate' | 'blue' | 'emerald' | 'amber' | 'red' | 'violet';

export interface ModeContext {
  projectHasRunner: (projectId: string) => boolean;
}

// The Team control plane: runners commit and push, so the pages that show that work are
// live. `/tasks` is the older name for `/work` (kept so the label stays truthful across
// the rename) and `/reviews` is the second-model verdict surface.
const LIVE_TEAM_ROUTES = new Set([
  'roster', 'tasks', 'work', 'runs', 'reviews', 'memory', 'gates',
]);

export function modeForRoute(pathname: string, ctx: ModeContext): SurfaceMode {
  const segments = (pathname || '').split('/').filter((segment) => segment !== '');
  if (segments.length === 0) return 'live'; // '' and '/' both mean the Team overview
  const head = segments[0];

  if (LIVE_TEAM_ROUTES.has(head)) return 'live';

  if (head === 'projects') {
    // A work item exists because something ran: /projects/:id/work/:taskId.
    if (segments[2] === 'work' && segments[3]) return 'live';
    const projectId = segments[1];
    if (!projectId) return 'unknown'; // the project index is a directory, not a claim
    return ctx.projectHasRunner(projectId) ? 'live' : 'unknown';
  }

  return 'unknown';
}

export function modeLabel(mode: SurfaceMode): { label: string; tone: BadgeTone } | null {
  if (mode === 'live') return { label: 'Live — agents commit', tone: 'red' };
  return null;
}
