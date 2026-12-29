import React, { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Search } from 'lucide-react';
import { RECALL_LABEL, searchOffice, type RecallHit } from './office-api';

/** "What does this worker know about…" answered from records, without asking a model. */
export function WorkerRecall({ profile, label, onOpenTask }: { profile: string; label: string; onOpenTask: (board: string, id: string) => void }) {
  const [text, setText] = useState('');
  const [query, setQuery] = useState('');
  useEffect(() => {
    const timer = setTimeout(() => setQuery(text.trim()), 200);
    return () => clearTimeout(timer);
  }, [text]);
  const search = useQuery({
    queryKey: ['team', 'office-search', profile, query],
    enabled: query.length >= 2,
    retry: false,
    queryFn: () => searchOffice(query, { profile, limit: 6 }),
  });
  const hits: RecallHit[] = search.data?.results ?? [];
  return (
    <section className="office-recall" aria-label="Recall">
      <label>
        <Search size={13} aria-hidden="true" />
        <input type="search" aria-label={`Search what ${label} knows`} placeholder={`What does ${label} know about…`} value={text} onChange={(e) => setText(e.target.value)} />
      </label>
      {query.length >= 2 ? (
        <div aria-live="polite">
          {search.isLoading ? <p className="office-muted">Searching…</p> : null}
          {search.isError ? <p className="office-muted">Search is unavailable right now.</p> : null}
          {search.isSuccess && !hits.length ? <p className="office-muted">Nothing recorded matches.</p> : null}
          {hits.map((hit) => {
            const body = (
              <>
                <small>{RECALL_LABEL[hit.kind]}{hit.at ? ` · ${hit.at.slice(0, 10)}` : ''}</small>
                {hit.title ? <strong>{hit.title}</strong> : null}
                <span>{hit.snippet}</span>
              </>
            );
            return hit.kind === 'task' && hit.board && hit.task_id
              ? <button type="button" key={hit.id} onClick={() => onOpenTask(hit.board!, hit.task_id!)}>{body}</button>
              : <article key={hit.id}>{body}</article>;
          })}
        </div>
      ) : null}
    </section>
  );
}
