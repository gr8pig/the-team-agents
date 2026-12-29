/** Small JSON helper for the office's own endpoints. Throws with the service's message. */
export async function officeJson<T>(url: string, init?: RequestInit): Promise<T> {
  const response = await fetch(url, {
    ...init,
    headers: { Accept: 'application/json', ...(init?.body ? { 'Content-Type': 'application/json' } : {}) },
  });
  const data = await response.json().catch(() => null);
  if (!response.ok || !data || data.ok === false) throw new Error(data?.error ?? `Request failed (${response.status})`);
  return data as T;
}

export type RecallHit = {
  id: string;
  kind: 'note' | 'fact' | 'message' | 'meeting' | 'task' | 'decision' | 'recommendation' | 'idea' | 'journal';
  title?: string;
  snippet: string;
  at?: string;
  profile?: string;
  project?: string;
  board?: string;
  task_id?: string;
  floor?: string;
};

export const RECALL_LABEL: Record<RecallHit['kind'], string> = {
  note: 'Note', fact: 'Lesson', message: 'Conversation', meeting: 'Meeting', task: 'Task',
  decision: 'Decision', recommendation: 'Suggestion', idea: 'Idea', journal: 'Floor journal',
};

/** Ranked, model-free search over what the office has recorded. */
export function searchOffice(query: string, options: { profile?: string; limit?: number } = {}) {
  const params = new URLSearchParams({ q: query, limit: String(options.limit ?? 8) });
  if (options.profile) params.set('profile', options.profile);
  return officeJson<{ results?: RecallHit[] }>(`/api/team/office/search?${params}`);
}
