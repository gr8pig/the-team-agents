import React, { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { BookOpen, CalendarDays, ChevronLeft, ChevronRight } from 'lucide-react';
import { FLOORS } from './office-model';

type FloorLog = { ok: boolean; error?: string; date?: string; summary_rich?: string; summary_eli14?: string; highlights?: string[]; updated_at?: string; log?: Omit<FloorLog, 'log'> | null };
// The API files floor logs under UTC dates.
const today = () => new Date().toISOString().slice(0, 10);

const shiftDate = (current: string, delta: number) => {
  try {
    const d = new Date(`${current}T12:00:00Z`);
    d.setUTCDate(d.getUTCDate() + delta);
    const result = d.toISOString().slice(0, 10);
    return result <= today() ? result : today();
  } catch {
    return today();
  }
};

export function FloorJournal({ floor, demo, initialMode = 'eli14' }: { floor: string; demo: boolean; initialMode?: 'rich' | 'eli14' }) {
  const [date, setDate] = useState(today);
  const [mode, setMode] = useState<'rich' | 'eli14'>(initialMode);
  const journal = useQuery({ queryKey: ['team', 'office-journal', floor, date], enabled: !demo && !!date, retry: false, staleTime: 30_000, queryFn: async (): Promise<FloorLog> => {
    try { const response = await fetch(`/api/team/office/floors/${encodeURIComponent(floor)}/log?${new URLSearchParams({ date })}`, { headers: { Accept: 'application/json' } }); const data = await response.json(); return response.ok ? data : { ok: false, error: data.error ?? 'The daily log could not be loaded.' }; }
    catch { return { ok: false, error: 'The floor journal service is not connected yet.' }; }
  } });
  const record = journal.data?.log ?? journal.data;
  const text = mode === 'rich' ? record?.summary_rich : record?.summary_eli14;
  const isToday = date === today();

  return <section className="office-journal" aria-label="Daily floor journal">
    <header>
      <div><span className="office-kicker"><BookOpen size={11} /> A RECORD OF THE DAY</span><h2>{FLOORS.find((f) => f.id === floor)?.name}</h2></div>
      <div className="office-journal-date-controls">
        <button type="button" className="office-day-step" title="Previous day" aria-label="Previous day" onClick={() => setDate((d) => shiftDate(d, -1))}><ChevronLeft size={13} /></button>
        <label><CalendarDays size={13} /><input type="date" aria-label="Floor journal date" value={date} max={today()} onChange={(e) => { if (e.target.value) setDate(e.target.value); }} /></label>
        <button type="button" className="office-day-step" title="Next day" aria-label="Next day" disabled={isToday} onClick={() => setDate((d) => shiftDate(d, 1))}><ChevronRight size={13} /></button>
        {!isToday ? <button type="button" className="office-journal-today-btn" onClick={() => setDate(today())}>Today</button> : null}
      </div>
    </header>
    <div className="office-summary-modes"><button aria-pressed={mode === 'eli14'} onClick={() => setMode('eli14')}>ELI14 · ~10 sentences</button><button aria-pressed={mode === 'rich'} onClick={() => setMode('rich')}>Rich knowledge · ~6 sentences</button></div>
    {demo ? <p className="office-journal-empty">Daily logs give each floor a lasting story: progress, decisions, blockers, and what comes next. Connect your team to read the recorded journal.</p> : journal.isLoading ? <p className="office-journal-empty">Loading the daily log…</p> : journal.data?.ok === false ? <p className="office-journal-empty">{journal.data.error}</p> : text ? <p className="office-journal-text">{text}</p> : <p className="office-journal-empty">No {mode === 'rich' ? 'rich knowledge' : 'ELI14'} log recorded for this floor on {date}.</p>}
    {record?.highlights?.length ? <ul>{record.highlights.map((item, i) => <li key={i}>{item}</li>)}</ul> : null}
    <footer>Daily floor log · UTC · {demo ? 'Sample office' : 'Recorded by the shared memory service'}</footer>
  </section>;
}
