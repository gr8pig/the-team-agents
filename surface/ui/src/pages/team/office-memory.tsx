import React from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link } from 'react-router-dom';
import { WorkerPersonaCard } from './office-chat';

type MemoryEntry = { id?: string; text: string; source?: string; created_at?: string };
type MemoryLayer = { summary?: string; focus?: string; updated_at?: string; status?: string; error?: string; entries?: MemoryEntry[]; items?: MemoryEntry[]; bank?: string };
export type OfficeMemory = { ok: boolean; profile?: string; error?: string; working?: MemoryLayer; long_term?: MemoryLayer; summary_rich?: string; summary_eli14?: string; summary_source?: string };

// The memory service owns scope, retention, and consolidation; the office reads it.
export function useWorkerMemory(profile: string, demo: boolean) {
  return useQuery({
    queryKey: ['team', 'office-memory', profile], enabled: !demo, retry: false, staleTime: 15_000,
    queryFn: async (): Promise<OfficeMemory> => {
      try {
        const response = await fetch(`/api/team/office/memory?${new URLSearchParams({ profile })}`, { headers: { Accept: 'application/json' } });
        const data = await response.json();
        if (!response.ok || data.ok !== true) return { ok: false, error: data.error ?? 'The worker memory service is unavailable.' };
        return data;
      } catch { return { ok: false, error: 'The worker memory service is not connected yet.' }; }
    },
  });
}
export function WorkerMemory({ profile, demo }: { profile: string; demo: boolean }) {
  const memory = useWorkerMemory(profile, demo);
  if (demo) return <div className="office-memory-preview"><span className="office-kicker">MEMORY LAYERS</span><h3>Context that stays with them</h3><p>The connected office reads each worker’s short-term context and long-term memory from the shared memory service.</p><div className="office-memory-layer"><strong>Short-term</strong><p>Current focus, recent observations, and working context.</p></div><div className="office-memory-layer"><strong>Long-term</strong><p>Sourced knowledge and retained learnings in the worker’s memory bank.</p></div><small>Sample office · no memory records are invented.</small></div>;
  if (memory.isLoading) return <p className="office-muted">Loading worker memory…</p>;
  if (!memory.data?.ok) return <div className="office-memory-preview"><h3>Memory not connected</h3><p>{memory.data?.error}</p><Link to="/memory" className="office-text-link">Open the memory service →</Link><button className="office-button" onClick={() => void memory.refetch()}>Retry memory</button></div>;
  return <div className="office-memory-content">{(['working', 'long_term'] as const).map((key) => {
    const layer = memory.data[key];
    // Newest first, and no summary that only repeats the focus or one of the notes.
    const entries = [...(layer?.entries ?? layer?.items ?? [])].reverse();
    const summary = layer?.summary && layer.summary !== layer.focus && !entries.some((e) => e.text.startsWith(layer.summary!)) ? layer.summary : '';
    return <section className="office-memory-layer" key={key} aria-label={key === 'working' ? 'Short-term memory' : 'Long-term memory'}><span className="office-kicker">{key === 'working' ? 'SHORT-TERM' : 'LONG-TERM'}</span><h3>{key === 'working' ? 'Working context' : 'Retained knowledge'}</h3>
      {layer?.error || layer?.status === 'unavailable' || !layer ? <p className="office-error" title={layer?.error}>{key === 'long_term' ? 'The long-term bank is unreachable right now.' : 'This memory layer is unavailable.'}{entries.length ? ' Showing what is stored here.' : ''}</p> : null}{layer ? <>
        {layer.focus ? <p><strong>Focus:</strong> {layer.focus}</p> : null}{summary ? <p>{summary}</p> : null}
        {entries.map((entry, i) => <article key={entry.id ?? i}><p>{entry.text}</p>{entry.source ? <small>Source · {entry.source}</small> : null}{entry.created_at ? <time>{new Date(entry.created_at).toLocaleString('en-GB')}</time> : null}</article>)}
        {!entries.length && !summary && !layer.focus ? <p className="office-muted">No {key === 'working' ? 'working context' : 'retained records'} recorded yet.</p> : null}
        {layer.bank ? <small>Bank · {layer.bank}</small> : null}{layer.updated_at ? <small>Updated · {new Date(layer.updated_at).toLocaleString('en-GB')}</small> : null}
      </> : null}
    </section>;
  })}<WorkingMemoryNote profile={profile} onSaved={() => void memory.refetch()} /><button className="office-button" onClick={() => void memory.refetch()}>Refresh memory</button></div>;
}

export function WorkerBriefing({ profile, personaId, demo }: { profile: string; personaId?: string; demo: boolean }) {
  const memory = useWorkerMemory(profile, demo);
  const [mode, setMode] = React.useState<'rich' | 'eli14'>('eli14');
  const summary = mode === 'rich' ? memory.data?.summary_rich : memory.data?.summary_eli14;
  return <><section className="office-briefing" aria-label="Worker briefing"><div className="office-summary-modes"><button aria-pressed={mode === 'eli14'} onClick={() => setMode('eli14')}>ELI14</button><button aria-pressed={mode === 'rich'} onClick={() => setMode('rich')}>Rich knowledge</button></div><span className="office-kicker">{mode === 'rich' ? 'ABOUT 3 SENTENCES' : 'ABOUT 5 SENTENCES'}</span>{demo ? <p className="office-muted">Connect your team to read this worker’s recorded summary. It explains their focus, what they know, and what they need from you.</p> : memory.isLoading ? <p className="office-muted">Loading the worker’s briefing…</p> : summary ? <p>{summary}</p> : <p className="office-muted">{memory.data?.error ?? 'No worker briefing recorded yet.'}</p>}<small>{memory.data?.summary_source === 'role-description' ? 'Reference role description · no current activity implied.' : 'Recorded by the shared memory service.'}</small></section><WorkerPersonaCard profile={personaId ?? profile} demo={demo} /></>;
}

function WorkingMemoryNote({ profile, onSaved }: { profile: string; onSaved: () => void }) {
  const [text, setText] = React.useState('');
  const [source, setSource] = React.useState('');
  const [pending, setPending] = React.useState(false);
  const [status, setStatus] = React.useState('');
  const save = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!text.trim() || pending) return;
    setPending(true); setStatus('');
    try {
      const response = await fetch('/api/team/office/memory/working', {
        method: 'POST', headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify({ profile, text: text.trim(), source: source.trim() || 'founder:office', author: 'founder' }),
      });
      const data = await response.json();
      if (!response.ok || data.ok !== true) throw new Error(data.error ?? 'Memory note could not be saved.');
      setText(''); setSource(''); setStatus('Saved to working memory.'); onSaved();
    } catch (error) { setStatus(error instanceof Error ? error.message : 'Memory note could not be saved.'); }
    finally { setPending(false); }
  };
  return <form className="office-memory-note" onSubmit={save} aria-label="Add working memory">
    <h3>Leave context for this worker</h3>
    <label>Observation<textarea aria-label="Working memory observation" value={text} onChange={(e) => setText(e.target.value)} maxLength={4000} rows={3} required /></label>
    <label>Source (optional)<input aria-label="Working memory source" value={source} onChange={(e) => setSource(e.target.value)} maxLength={200} placeholder="Task, document or meeting reference" /></label>
    <button className="office-button" disabled={pending || !text.trim()}>{pending ? 'Saving…' : 'Save working memory'}</button>
    {status ? <p role="status">{status}</p> : null}
  </form>;
}
