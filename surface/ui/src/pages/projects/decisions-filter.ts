// Pure filtering/counting helpers for the decisions page, kept out of the
// component so they can run under `node --test` with no JSX and no query
// client — the same split as bands.ts / attribution.ts.
import type { DecisionItem } from '../../team-api';

export interface DecisionFilters {
  /** A group id, or '' for every group. */
  group: string;
  unansweredOnly: boolean;
  blockingOnly: boolean;
  /** A domain slug, or '' for every domain. */
  domain: string;
  /** A kind value, or '' for every kind. */
  kind: string;
}

export const EMPTY_FILTERS: DecisionFilters = { group: '', unansweredOnly: false, blockingOnly: false, domain: '', kind: '' };

/** Every predicate is an AND; an empty string or false flag never excludes. */
export function filterDecisionItems(items: DecisionItem[], filters: DecisionFilters): DecisionItem[] {
  return items.filter((item) => {
    if (filters.group && item.group !== filters.group) return false;
    if (filters.unansweredOnly && item.answer != null) return false;
    if (filters.blockingOnly && item.blocking !== true) return false;
    if (filters.domain && item.domain !== filters.domain) return false;
    if (filters.kind && item.kind !== filters.kind) return false;
    return true;
  });
}

/** Item count per group id, for the group-tab badges (before the group filter itself is applied). */
export function countByGroup(items: DecisionItem[]): Record<string, number> {
  const counts: Record<string, number> = {};
  for (const item of items) counts[item.group] = (counts[item.group] ?? 0) + 1;
  return counts;
}

/** Distinct values of a string field, in first-appearance order (registry order, not alphabetical). */
function distinct(items: DecisionItem[], pick: (item: DecisionItem) => string): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const item of items) {
    const value = pick(item);
    if (!seen.has(value)) {
      seen.add(value);
      out.push(value);
    }
  }
  return out;
}

export const domainOptions = (items: DecisionItem[]): string[] => distinct(items, (i) => i.domain);
export const kindOptions = (items: DecisionItem[]): string[] => distinct(items, (i) => i.kind);
