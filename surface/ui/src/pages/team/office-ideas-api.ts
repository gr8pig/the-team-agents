// Data access for the Ideas surface in the conglomerate office.
//
// These endpoints live under `/api/team/office/ideas` (built separately from
// this UI) and follow the shared office contract: `{ok:true, …}` on success,
// `{ok:false,error}` on refusal. A stale revision comes back as HTTP 409 so the
// form can tell "someone else changed this" apart from an ordinary refusal.
//
// Reads go through React Query; writes are plain `fetch` calls with no retry —
// a write is never replayed, so the caller shows the refusal and refreshes.
import { useQuery } from '@tanstack/react-query';

const IDEAS = '/api/team/office/ideas';

export type IdeaState =
  | 'proposed'
  | 'discussing'
  | 'ready'
  | 'accepted'
  | 'deferred'
  | 'rejected'
  | 'verified'
  | 'inconclusive'
  | 'unsuccessful';

export interface IdeaEvent {
  id: string;
  kind: string;
  actor: string;
  text?: string | null;
  created_at?: string | null;
  stance?: string | null;
  evidence?: string[] | null;
  [key: string]: unknown;
}

export interface IdeaReview {
  status: 'queued' | 'running' | 'completed' | 'failed';
  error?: string | null;
}

export interface IdeaTask {
  board: string;
  id: string;
}

export interface Idea {
  id: string;
  author: string;
  recipient: string;
  project: string;
  title: string;
  observation: string;
  proposal: string;
  benefit: string;
  experiment: string;
  uncertainties?: string | null;
  evidence: string[];
  state: IdeaState;
  revision: number;
  created_at: string;
  updated_at: string;
  events: IdeaEvent[];
  review: IdeaReview | null;
  task: IdeaTask | null;
}

export interface IdeaAgent {
  id: string;
  label: string;
  project: string;
  description?: string | null;
}

export interface IdeaProject {
  id: string;
  name: string;
}

export interface IdeasDirectory {
  ok: boolean;
  agents: IdeaAgent[];
  projects: IdeaProject[];
  error?: string;
}

export interface IdeasList {
  ok: boolean;
  ideas: Idea[];
  error?: string;
}

export interface IdeasDetail {
  ok: boolean;
  idea: Idea;
  error?: string;
}

/** The result of every Ideas call. Nothing here is thrown. */
export interface IdeasResult<T> {
  payload: T | null;
  error: string | null;
  status: number | null;
}

async function ideasFetch<T>(path: string, init?: RequestInit): Promise<IdeasResult<T>> {
  try {
    const res = await fetch(`${IDEAS}${path}`, {
      headers: {
        Accept: 'application/json',
        ...(init?.body ? { 'Content-Type': 'application/json' } : {}),
      },
      ...init,
    });
    let parsed: unknown = null;
    try {
      parsed = await res.json();
    } catch {
      // A non-JSON answer (proxy page, empty body) is a refusal, not a throw.
    }
    const body = parsed && typeof parsed === 'object' ? (parsed as Record<string, unknown>) : null;
    const reported = typeof body?.error === 'string' ? body.error : null;
    if (!res.ok) {
      return { payload: (parsed as T | null) ?? null, error: reported ?? `${res.status} ${res.statusText || 'error'}`, status: res.status };
    }
    return { payload: (parsed as T | null) ?? null, error: reported, status: res.status };
  } catch (e) {
    return { payload: null, error: e instanceof Error ? e.message : 'Network error', status: null };
  }
}

const query = { staleTime: 15_000, retry: false, refetchOnWindowFocus: false } as const;

export function useIdeasDirectory(demo: boolean) {
  return useQuery({
    queryKey: ['team', 'office-ideas', 'directory'],
    queryFn: () => ideasFetch<IdeasDirectory>('/directory'),
    enabled: !demo,
    ...query,
  });
}

export function useIdeasList(scope: { profile?: string; project?: string }, demo: boolean) {
  const qs = new URLSearchParams();
  if (scope.profile) qs.set('profile', scope.profile);
  if (scope.project) qs.set('project', scope.project);
  const q = qs.toString();
  return useQuery({
    queryKey: ['team', 'office-ideas', 'list', scope.profile ?? '*', scope.project ?? '*'],
    queryFn: () => ideasFetch<IdeasList>(q ? `?${q}` : ''),
    enabled: !demo,
    refetchInterval: 15_000,
    ...query,
  });
}

export function useIdea(id: string | null, demo: boolean) {
  return useQuery({
    queryKey: ['team', 'office-ideas', 'idea', id ?? '*'],
    queryFn: () => ideasFetch<IdeasDetail>(`/${encodeURIComponent(id!)}`),
    enabled: !demo && id != null && id.length > 0,
    refetchInterval: 15_000,
    ...query,
  });
}

// ---- Writes (no retry) -----------------------------------------------------

export interface IdeaInput {
  author: 'founder';
  recipient: string;
  project: string;
  title: string;
  observation: string;
  proposal: string;
  benefit: string;
  experiment: string;
  uncertainties?: string;
  evidence: string[];
}

export function createIdea(input: IdeaInput) {
  return ideasFetch<IdeasDetail>('', { method: 'POST', body: JSON.stringify(input) });
}

export type IdeaAction =
  | { action: 'comment'; text: string }
  | { action: 'decide'; state: 'accepted' | 'deferred' | 'rejected'; text: string }
  | { action: 'redirect'; recipient: string; text: string }
  | { action: 'request_review' }
  | { action: 'cancel_review' }
  | { action: 'revise'; proposal: string; experiment: string; text: string }
  | { action: 'outcome'; state: 'verified' | 'inconclusive' | 'unsuccessful'; text: string; evidence: string[] }
  | { action: 'create_task' };

export function ideaAction(id: string, revision: number, action: IdeaAction) {
  return ideasFetch<IdeasDetail>(`/${encodeURIComponent(id)}/actions`, {
    method: 'POST',
    body: JSON.stringify({ ...action, actor: 'founder', revision }),
  });
}
