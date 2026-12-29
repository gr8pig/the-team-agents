// Shared pieces for the Projects surface: the registry index and one project page.
//
// The registry is fail-soft like every other Team source, so nothing here prints
// a value it does not have: a missing rollup reads as `—`, a missing repo remote
// reads as "no remote recorded", and a link row is drawn from the registry's own
// name/url/note triple so a card is always answerable to the YAML line it came from.
import React from 'react';
import { Link } from 'react-router-dom';
import { ExternalLink } from 'lucide-react';
import { Badge } from '../../ui';
import type { TeamProject, TeamProjectLink } from '../../team-api';
import { statusLabel, statusTone } from '../team/common';

/**
 * The host of a git remote, for the "which forge is this on" badge.
 *
 * Remotes are written three ways in the registry (`git@github.com:owner/repo.git`,
 * `https://github.com/owner/repo.git`, or nothing at all), and all three have to
 * answer the same way or the badge is noise.
 */
export function repoHost(remote?: string | null): string | null {
  const value = (remote ?? '').trim();
  if (!value) return null;
  const scp = /^[^/@\s]+@([^:/\s]+):/.exec(value);
  if (scp) return scp[1];
  try {
    const host = new URL(value).hostname;
    if (host) return host;
  } catch {
    // Not a URL — a bare path or a host-only remote. Handled by the split below.
  }
  const first = value.replace(/\.git$/, '').replace(/^\/+/, '').split('/').filter(Boolean);
  return first.length > 0 ? first[0] : null;
}

/** Status and kind, the two chips every project card carries. */
export function ProjectChips({ project, domainCount }: { project: TeamProject; domainCount?: number | null }) {
  return (
    <>
      <Badge label={statusLabel(project.status)} tone={statusTone(project.status)} />
      {project.kind ? <Badge label={project.kind} tone="violet" /> : null}
      {domainCount != null && domainCount > 0 ? <Badge label={`${domainCount} domain${domainCount === 1 ? '' : 's'}`} tone="blue" /> : null}
    </>
  );
}

/**
 * One registry link. A `/`-prefixed url is an in-app route; anything else (an
 * external site) opens in its own tab.
 */
export function ProjectLinkRow({ link }: { link: TeamProjectLink }) {
  const url = (link.url ?? '').trim();
  if (!url) return null;
  const name = (link.name ?? '').trim() || url;
  const inApp = url.startsWith('/') && !url.startsWith('//');
  const body = (
    <>
      <span className="font-mono text-[11px] text-text-3">{url}</span>
      <span className="min-w-0 flex-1">
        <span className="block text-sm font-medium text-text">{name}</span>
        {link.note ? <span className="mt-0.5 block text-xs text-text-2">{link.note}</span> : null}
      </span>
      {inApp ? null : <ExternalLink size={13} className="shrink-0 text-text-3" />}
    </>
  );
  if (inApp) {
    return (
      <Link to={url} className="flex items-center gap-3 rounded-control border border-line-2 bg-surface px-4 py-3 shadow-sm transition hover:border-primary">
        {body}
      </Link>
    );
  }
  return (
    <a href={url} target="_blank" rel="noreferrer" className="flex items-center gap-3 rounded-control border border-line-2 bg-surface px-4 py-3 shadow-sm transition hover:border-primary">
      {body}
    </a>
  );
}

/**
 * Resolve the ids in `subprojects` against the registry listing. An id the listing
 * does not know is still drawn (with its raw id as the name) rather than dropped:
 * a half-written registry should be visible, not silently shortened.
 */
export interface SubprojectRef {
  id: string;
  name: string;
  known: boolean;
}

export function subprojectRefs(project: TeamProject, byId: Map<string, TeamProject>): SubprojectRef[] {
  return (project.subprojects ?? [])
    .filter((id): id is string => typeof id === 'string' && id.length > 0)
    .map((id) => {
      const known = byId.get(id);
      return { id, name: known?.name ?? id, known: known != null };
    });
}

/** The name of the project a row hangs off, falling back to its raw id. */
export function parentName(project: TeamProject, byId: Map<string, TeamProject>): string | null {
  const parent = (project.parent ?? '').trim();
  if (!parent) return null;
  return byId.get(parent)?.name ?? parent;
}
