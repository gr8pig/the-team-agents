// Layout from the kit's "Chats - Layout V1": 10px page gutter, 296px sidebar
// on the page background, main body as a 16px-radius surface with a 72px
// top bar. Below lg the sidebar becomes an overlay drawer, so every page has to
// work at 375px.
//
// The sidebar has two groups:
//   Team     the control plane (Overview, Office, Work board, Agents, Task plan,
//            Runs, Reviews, Memory, Gates)
//   Projects generated from projects.yaml at build time (nav.ts + the
//            generated registry module), so a provisioned project appears in
//            the nav without editing this file
import { useEffect, useState } from 'react';
import { NavLink, Outlet, useLocation } from 'react-router-dom';
import { useQueryClient } from '@tanstack/react-query';
import { Brain, Building2, CirclePlay, ClipboardCheck, CornerDownRight, DoorOpen, FolderKanban, LayoutDashboard, Menu, MoonStar, RefreshCw, SquareKanban, SunMedium, Users, X } from 'lucide-react';
import { Badge, SurfaceModeContext } from './ui';
import { CommandPalette } from './palette';
import { ToastHost } from './toast';
import { projectNav } from './nav';
import { modeForRoute, modeLabel } from './mode';
import { PROJECTS } from './registry.generated';

// The Team surface: the control plane (dashboard, roster, kanban, runs, memory,
// human gates). It is the landing experience: `/` is the overview. The
// `Projects` group under it is the registry. Paths are absolute because
// `Overview` is the index route.
export const TEAM_PAGES = [
  { path: '/', label: 'Overview', icon: LayoutDashboard },
  { path: '/office', label: 'Office', icon: Building2 },
  { path: '/work', label: 'Work board', icon: SquareKanban },
  { path: '/roster', label: 'Agents', icon: Users },
  { path: '/tasks', label: 'Task plan', icon: ClipboardCheck },
  { path: '/runs', label: 'Runs', icon: CirclePlay },
  { path: '/reviews', label: 'Reviews', icon: ClipboardCheck },
  { path: '/memory', label: 'Memory', icon: Brain },
  { path: '/gates', label: 'Gates', icon: DoorOpen },
] as const;

// Non-index Team routes, one page module each under src/pages/team/<name>.tsx.
export const TEAM_ROUTES = ['office', 'roster', 'tasks', 'runs', 'reviews', 'memory', 'gates'] as const;
const TEAM_SEGMENTS = new Set<string>([...TEAM_ROUTES, 'work']);

const PAGE_LABEL: Record<string, string> = {
  ...Object.fromEntries(TEAM_PAGES.map((p) => [p.path.slice(1), p.label])),
  projects: 'Projects',
};

const link = ({ isActive }: { isActive: boolean }) =>
  `flex h-[43px] items-center gap-2 rounded-control py-2 pl-3 pr-2.5 text-sm transition ${isActive ? 'bg-nav-active text-white shadow-sm' : 'text-text-2 hover:bg-surface'}`;

/**
 * The second level of the nav: the Team tabs, sticky at the top of the scroll
 * area so they are always one tap away on a phone (the sidebar is a drawer
 * below lg).
 */
function TeamTabs() {
  return (
    <nav aria-label="Team surface" className="team-subnav">
      {TEAM_PAGES.map(({ path, label, icon: Icon }) => (
        <NavLink key={label} to={path} end={path === '/'} className="team-tab">
          <Icon size={14} />
          <span>{label}</span>
        </NavLink>
      ))}
      <NavLink to="/projects" className="team-tab team-tab-end">
        <FolderKanban size={14} />
        <span>Projects</span>
      </NavLink>
    </nav>
  );
}

export function Shell() {
  const [dark, setDark] = useState(() => localStorage.getItem('team_theme') === 'dark');
  useEffect(() => {
    document.documentElement.classList.toggle('dark', dark);
    localStorage.setItem('team_theme', dark ? 'dark' : 'light');
  }, [dark]);

  const [navOpen, setNavOpen] = useState(false);
  const qc = useQueryClient();
  const { pathname } = useLocation();
  useEffect(() => setNavOpen(false), [pathname]);
  // The header names the first path segment, so `/projects/harbor` reads
  // "Projects" and the page's own header carries the project name.
  const segment = pathname.split('/')[1] ?? '';
  const title = PAGE_LABEL[segment] ?? 'Team';
  const mode = modeForRoute(pathname, {
    projectHasRunner: (id) => PROJECTS.some((project) => project.id === id && project.hasRunner === true),
  });
  const modeBadge = modeLabel(mode);
  const projectId = segment === 'projects' ? (pathname.split('/')[2] ?? '') : '';
  const projectName = projectId ? (PROJECTS.find((project) => project.id === projectId)?.name ?? null) : null;
  // The sticky strip belongs to the Team surface and to Projects (both are
  // second-level groups the sidebar cannot reach on a phone).
  const onTeamSurface = pathname === '/' || TEAM_SEGMENTS.has(segment) || segment === 'projects';

  return (
    <SurfaceModeContext.Provider value={mode}>
    <CommandPalette />
    <ToastHost />
    <div className="flex min-h-screen gap-0 p-2.5">
      {navOpen ? <button type="button" aria-label="Close navigation" onClick={() => setNavOpen(false)} className="fixed inset-0 z-20 bg-black/40 lg:hidden" /> : null}
      <aside className={`${navOpen ? 'fixed inset-y-0 left-0 z-30 flex w-[296px] overflow-y-auto bg-bg' : 'hidden'} shrink-0 flex-col gap-10 px-6 pb-4 pt-6 lg:flex lg:static lg:w-[296px] lg:bg-transparent`}>
        <div className="flex items-center gap-3">
          <div className="flex h-8 w-8 items-center justify-center rounded-full bg-nav-active text-sm font-semibold text-white">T</div>
          <div className="flex-1">
            <div className="text-base font-medium text-text">The Team</div>
            {projectName ? <div className="text-xs text-text-3">{projectName}</div> : null}
          </div>
          <button type="button" aria-label="Close navigation" onClick={() => setNavOpen(false)} className="text-text-2 lg:hidden"><X size={18} /></button>
        </div>

        <nav className="flex flex-1 flex-col gap-10">
          <div className="flex flex-col gap-3">
            <div className="px-2.5 text-xs font-medium uppercase tracking-[0.1em] text-text-3">Team</div>
            <div className="flex flex-col gap-0.5">
              {TEAM_PAGES.map(({ path, label, icon: Icon }) => (
                <NavLink key={label} to={path} end={path === '/'} className={link}>
                  <Icon size={16} />
                  <span className="flex-1">{label}</span>
                </NavLink>
              ))}
            </div>
          </div>

          <div className="flex flex-col gap-3">
            <div className="px-2.5 text-xs font-medium uppercase tracking-[0.1em] text-text-3">Projects</div>
            <div className="flex flex-col gap-0.5">
              <NavLink to="/projects" end className={link}>
                <FolderKanban size={16} />
                <span className="flex-1">All projects</span>
              </NavLink>
              {projectNav(PROJECTS).map((entry) => (
                <NavLink
                  key={entry.id}
                  to={`/projects/${entry.id}`}
                  className={(state) => `${link(state)}${entry.indented ? ' ml-4' : ''}`}
                >
                  {/* A sub-project is drawn as a child of its parent: indented,
                      with the same corner marker the index cards use. */}
                  {entry.indented ? <CornerDownRight size={14} className="shrink-0 text-text-3" /> : <entry.icon size={16} />}
                  <span className={`flex-1 truncate${entry.planned ? ' text-text-3' : ''}`}>{entry.name}</span>
                </NavLink>
              ))}
            </div>
          </div>
        </nav>

        <div className="flex flex-col gap-1.5">
          <button type="button" onClick={() => qc.invalidateQueries()} className="btn-primary flex h-[42px] items-center justify-center gap-2 rounded-control text-sm font-medium">
            <RefreshCw size={15} /> Refresh data
          </button>
          <p className="text-center text-xs text-text-3">
            <span className="font-mono">⌘K</span> to search
          </p>
        </div>
      </aside>

      <main className="flex min-w-0 flex-1 flex-col overflow-hidden rounded-card border border-line bg-surface">
        <header className="flex min-h-[72px] shrink-0 flex-wrap items-center justify-between gap-x-4 gap-y-2 border-b border-line-2 px-4 py-3 lg:px-6">
          <div className="flex items-center gap-2">
            <button type="button" aria-label="Open navigation" onClick={() => setNavOpen(true)} className="-ml-1 text-text-2 lg:hidden"><Menu size={20} /></button>
            <span className="text-base font-medium text-text">{title}</span>
            {modeBadge ? <Badge label={modeBadge.label} tone={modeBadge.tone} /> : null}
          </div>
          <div className="flex flex-wrap items-center gap-2 lg:gap-4">
            <button type="button" onClick={() => setDark((v) => !v)} className="flex h-8 items-center gap-1 rounded-control border border-line bg-surface-2 px-3 text-xs font-medium text-text shadow-sm">
              {dark ? <SunMedium size={12} /> : <MoonStar size={12} />} {dark ? 'Light' : 'Dark'}
            </button>
          </div>
        </header>
        <div className={`flex-1 overflow-auto p-4 ${segment === 'office' ? 'lg:p-5' : 'lg:p-10'}`}>
          <div className={`mx-auto ${segment === 'office' ? 'max-w-[1600px]' : 'max-w-7xl'} space-y-6`}>
            {onTeamSurface ? <TeamTabs /> : null}
            <Outlet />
          </div>
        </div>
      </main>
    </div>
    </SurfaceModeContext.Provider>
  );
}
