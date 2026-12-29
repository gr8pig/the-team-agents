// Cmd+K / Ctrl+K command palette: jump to any page, any project, any office
// desk or floor, or search what the team has recorded. Mounted once in the
// Router; no props.
import React, { useEffect, useMemo, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { BookOpen, Building2, FolderKanban, Search, UserRound } from 'lucide-react';
import { TEAM_PAGES } from './shell';
import { projectNav } from './nav';
import { PROJECTS } from './registry.generated';
import { RECALL_LABEL, searchOffice, type RecallHit } from './pages/team/office-api';
import { FLOORS, WORKERS, officePath, workerFor } from './pages/team/office-model';

type Icon = React.ComponentType<{ size?: number; className?: string }>;
type Kind = 'page' | 'worker' | 'record';
interface Result { id: string; label: string; sublabel?: string; icon: Icon; kind: Kind; path: string; tag?: string }

const TAG: Record<Kind, string | null> = { page: null, worker: 'Office', record: 'Record' };

// Every office desk and floor, searchable by name, role or floor.
const PEOPLE: (Result & { words: string })[] = [
  ...WORKERS.map((w) => {
    const floor = FLOORS.find((f) => f.id === w.floor)?.name ?? w.floor;
    return { id: `worker-${w.id}`, label: w.label, sublabel: floor, words: `${w.label} ${w.role} ${floor}`, icon: UserRound, kind: 'worker' as const, path: officePath(w) };
  }),
  ...FLOORS.map((f) => ({ id: `floor-${f.id}`, label: `${f.name} floor`, sublabel: `Office floor ${f.level}`, words: `${f.name} floor office`, icon: Building2, kind: 'worker' as const, path: `/office?${new URLSearchParams({ floor: f.id, worker: WORKERS.find((w) => w.floor === f.id)?.id ?? '' })}` })),
];

/** Where a remembered record is best read. */
function recordPath(hit: RecallHit): string {
  if (hit.kind === 'decision' && hit.project) return `/projects/${encodeURIComponent(hit.project)}/decisions`;
  const worker = workerFor(hit.profile, hit.project) ?? WORKERS.find((w) => w.floor === hit.floor || w.project === hit.project);
  if (!worker) return '/office';
  if (hit.kind === 'task' && hit.board && hit.task_id) return officePath(worker, { task: `${hit.board}:${hit.task_id}` });
  if (hit.kind === 'message') return officePath(worker, { talk: '1' });
  if (hit.kind === 'idea') return officePath(worker, { tab: 'ideas' });
  return officePath(worker, { tab: 'memory' });
}

// Case-insensitive substring match; -1 = no match, 0 = prefix match, 1 = substring match elsewhere.
function rank(haystack: string, q: string): number {
  const idx = haystack.toLowerCase().indexOf(q.toLowerCase());
  return idx < 0 ? -1 : idx === 0 ? 0 : 1;
}

export function CommandPalette() {
  const navigate = useNavigate();
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState('');
  const [activeIndex, setActiveIndex] = useState(0);
  const [settled, setSettled] = useState('');
  useEffect(() => {
    const timer = setTimeout(() => setSettled(query.trim()), 200);
    return () => clearTimeout(timer);
  }, [query]);
  const records = useQuery({
    queryKey: ['team', 'office-search', 'founder', settled],
    enabled: open && settled.length >= 3,
    retry: false,
    queryFn: () => searchOffice(settled, { limit: 8 }),
  });

  const staticPages: Result[] = useMemo(
    () => [
      // The Team surface first: it is the landing experience, so ⌘K should
      // rank it the way the sidebar does.
      ...TEAM_PAGES.map((p) => ({ id: `page-team-${p.path}`, label: p.label, icon: p.icon, kind: 'page' as const, path: p.path })),
      // Then the projects, in registry order: the registry is the surface's
      // subject now, and a tie on match position keeps this near the top.
      { id: 'page-projects', label: 'Projects', sublabel: 'All projects', icon: FolderKanban, kind: 'page' as const, path: '/projects' },
      ...projectNav(PROJECTS).map((p) => ({
        id: `project-${p.id}`,
        label: p.name,
        sublabel: p.parent ? `Sub-project of ${PROJECTS.find((q) => q.id === p.parent)?.name ?? p.parent}` : 'Project',
        icon: p.icon,
        kind: 'page' as const,
        path: `/projects/${p.id}`,
      })),
    ],
    [],
  );

  const results = useMemo(() => {
    const q = query.trim();
    if (!q) return staticPages;
    const pages = staticPages.map((p) => ({ r: p, rank: rank(p.label, q) })).filter((x) => x.rank >= 0);
    const people = PEOPLE.map((p) => ({ r: p, rank: rank(p.label, q) >= 0 ? rank(p.label, q) : rank(p.words, q) >= 0 ? 2 : -1 })).filter((x) => x.rank >= 0);
    // Records are already ranked by the service and follow the direct name matches.
    const found: Result[] = settled === q ? (records.data?.results ?? []).map((hit) => ({
      id: `record-${hit.id}`, label: hit.title || hit.snippet, sublabel: hit.title ? hit.snippet : undefined,
      icon: BookOpen, kind: 'record' as const, path: recordPath(hit), tag: RECALL_LABEL[hit.kind],
    })) : [];
    return [...[...pages, ...people].sort((a, b) => a.rank - b.rank).map((x): Result => x.r), ...found];
  }, [query, settled, records.data, staticPages]);

  useEffect(() => setActiveIndex(0), [query, open]);

  useEffect(() => {
    function onKeyDown(e: KeyboardEvent) {
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
        e.preventDefault();
        setOpen((o) => {
          if (o) { setQuery(''); setActiveIndex(0); }
          return !o;
        });
        return;
      }
      if (!open && e.key === '/') {
        const el = document.activeElement;
        const typing = el instanceof HTMLInputElement || el instanceof HTMLTextAreaElement || (el as HTMLElement | null)?.isContentEditable;
        if (!typing) { e.preventDefault(); setOpen(true); }
      }
    }
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [open]);

  if (!open) return null;

  const close = () => { setOpen(false); setQuery(''); setActiveIndex(0); };
  const go = (path: string) => { navigate(path); close(); };
  const index = Math.min(activeIndex, Math.max(results.length - 1, 0));

  const onDialogKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Escape') { e.preventDefault(); close(); }
    else if (e.key === 'ArrowDown') { e.preventDefault(); setActiveIndex((i) => Math.min(i + 1, results.length - 1)); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); setActiveIndex((i) => Math.max(i - 1, 0)); }
    else if (e.key === 'Enter') { e.preventDefault(); const r = results[index]; if (r) go(r.path); }
  };

  return (
    <div className="fixed inset-0 z-50 flex justify-center bg-black/40 pt-[15vh]" onClick={close}>
      <div onClick={(e) => e.stopPropagation()} onKeyDown={onDialogKeyDown} className="h-fit w-full max-w-[560px] overflow-hidden rounded-card border border-line-2 bg-surface shadow-lg">
        <div className="flex items-center gap-2 border-b border-line-2 px-4 py-3">
          <Search size={16} className="text-text-3" />
          <input
            autoFocus
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            aria-label="Search everything"
            placeholder="Jump to a page or person, or search what the team knows…"
            className="flex-1 rounded-control bg-surface-2 px-3 py-2 text-sm text-text outline-none"
          />
        </div>
        <ul className="max-h-80 overflow-auto p-2">
          {results.length === 0 ? <li className="px-3 py-6 text-center text-sm text-text-3">No matches</li> : null}
          {results.map((r, i) => (
            <li key={r.id}>
              <button
                type="button"
                ref={i === index ? (el) => el?.scrollIntoView({ block: 'nearest' }) : undefined}
                onClick={() => go(r.path)}
                onMouseEnter={() => setActiveIndex(i)}
                className={`flex w-full items-center gap-3 rounded-control px-3 py-2 text-left text-sm ${i === index ? 'bg-surface-2 text-text' : 'text-text-2'}`}
              >
                <r.icon size={16} className="text-text-3" />
                <span className="min-w-0 flex-1">
                  <span className="block truncate">{r.label}</span>
                  {r.sublabel ? <span className="block truncate text-xs text-text-3">{r.sublabel}</span> : null}
                </span>
                {r.tag ?? TAG[r.kind] ? <span className="rounded-chip border border-line px-1.5 py-0.5 text-xs text-text-3">{r.tag ?? TAG[r.kind]}</span> : null}
              </button>
            </li>
          ))}
        </ul>
        <div className="flex items-center justify-end gap-3 border-t border-line-2 px-4 py-2 text-xs text-text-3">
          ↑↓ navigate · ↵ open · esc close
        </div>
      </div>
    </div>
  );
}
