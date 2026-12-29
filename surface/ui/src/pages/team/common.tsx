// Shared pieces for the Team surface. The rule the whole surface is built on:
// the team API is fail-soft, so a card either draws a value or draws the
// reason it could not — it never draws `undefined` and never blanks the page.
import React, { useEffect, useRef, useState } from 'react';
import { Check, Copy, X } from 'lucide-react';
import { ErrorBox, Skeleton, type BadgeTone } from '../../ui';
import type { TeamStatus } from '../../team-api';

/** What one card says when its own collector came back degraded or missing. */
export function DegradedNote({ status, what }: { status: TeamStatus; what: string }) {
  if (!status.degraded) return null;
  return <ErrorBox title={`${what} unavailable`} description={status.error ?? 'The team API reported this section as degraded.'} />;
}

export function Loading() {
  return <Skeleton />;
}

/** A quiet placeholder for "the call worked, it just has nothing in it". */
export function EmptyNote({ children }: { children: React.ReactNode }) {
  return <p className="text-sm text-text-3">{children}</p>;
}

/**
 * Copies text to the clipboard. The surface is HTTPS + basic auth, so the
 * async clipboard exists; if the browser refuses anyway the button still
 * shows the value is copyable rather than throwing at the founder.
 */
export function CopyButton({ value, label = 'Copy', title }: { value: string; label?: string; title?: string }) {
  const [copied, setCopied] = useState(false);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    if (!copied) return;
    const id = setTimeout(() => setCopied(false), 1600);
    return () => clearTimeout(id);
  }, [copied]);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(value);
      setCopied(true);
      setFailed(false);
    } catch {
      // Keep failures visible so the user knows the output was not copied.
      setCopied(false);
      setFailed(true);
    }
  };
  return (
    <button
      type="button"
      onClick={() => void copy()}
      title={title ?? value}
      className="action-button shrink-0"
      aria-live="polite"
    >
      {copied ? <Check size={12} /> : <Copy size={12} />}
      {copied ? 'Copied' : failed ? 'Copy failed · try again' : label}
    </button>
  );
}

/**
 * One bar for a drainable resource. `value` is already a percentage; a null
 * reading draws an empty track rather than a confident-looking 0%.
 */
export function Meter({ label, value, hint }: { label: string; value: number | null; hint?: string }) {
  const pct = typeof value === 'number' && Number.isFinite(value) ? Math.max(0, Math.min(100, value)) : null;
  const bar = pct == null ? 'bg-line' : pct >= 90 ? 'bg-danger' : pct >= 75 ? 'bg-warning' : 'bg-primary';
  return (
    <div className="rounded-control border border-line bg-surface-2 px-4 py-3">
      <div className="flex items-baseline justify-between gap-2">
        <span className="text-xs uppercase tracking-[0.08em] text-text-3">{label}</span>
        <span className="text-sm font-medium text-text">{pct == null ? '—' : `${pct.toFixed(0)}%`}</span>
      </div>
      <div className="mt-2 h-1.5 w-full overflow-hidden rounded-chip bg-line">
        <div className={`h-full ${bar}`} style={{ width: `${pct ?? 0}%` }} />
      </div>
      {hint ? <div className="mt-2 text-xs text-text-3">{hint}</div> : null}
    </div>
  );
}

/**
 * A drawer that is a full-height sheet on a phone and a right-hand panel from
 * `sm` up — the drawers and the task form are both used one-handed, and a
 * half-height modal under a keyboard is unusable at 390×844.
 */
export function Sheet({ open, title, onClose, children, footer }: { open: boolean; title: string; onClose: () => void; children: React.ReactNode; footer?: React.ReactNode }) {
  const dialog = useRef<HTMLElement>(null);
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    if (!open) return;
    const previous = document.activeElement as HTMLElement | null;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = 'hidden';
    dialog.current?.focus();
    const keydown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') { event.preventDefault(); close.current(); }
      if (event.key !== 'Tab' || !dialog.current) return;
      const controls = [...dialog.current.querySelectorAll<HTMLElement>('button:not(:disabled), a[href], input:not(:disabled), select:not(:disabled), textarea:not(:disabled), [tabindex="0"]')].filter((el) => el.getClientRects().length > 0);
      const first = controls[0];
      const last = controls[controls.length - 1];
      if (!first) { event.preventDefault(); return; }
      if (event.shiftKey && (document.activeElement === first || document.activeElement === dialog.current)) { event.preventDefault(); last.focus(); }
      else if (!event.shiftKey && (document.activeElement === last || document.activeElement === dialog.current)) { event.preventDefault(); first.focus(); }
    };
    document.addEventListener('keydown', keydown);
    return () => { document.removeEventListener('keydown', keydown); document.body.style.overflow = previousOverflow; previous?.focus({ preventScroll: true }); };
  }, [open]);
  if (!open) return null;
  return (
    <div className="team-sheet-backdrop" onClick={onClose}>
      <section
        ref={dialog}
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        aria-label={title}
        onClick={(e) => e.stopPropagation()}
        className="team-sheet"
      >
        <header className="flex shrink-0 items-center justify-between gap-3 border-b border-line-2 px-4 py-3">
          <h2 className="text-sm font-medium text-text">{title}</h2>
          <button type="button" onClick={onClose} aria-label="Close" className="text-text-2"><X size={18} /></button>
        </header>
        <div className="flex-1 overflow-auto p-4">{children}</div>
        {footer ? <footer className="shrink-0 border-t border-line-2 px-4 py-3">{footer}</footer> : null}
      </section>
    </div>
  );
}

// ---- Formatting -----------------------------------------------------------
// Nothing here may print `undefined`, `NaN` or an empty string: every Team
// number comes from a fail-soft collector, so any of them can be absent.

export const fmtInt = (n?: number | null) => (typeof n === 'number' && Number.isFinite(n) ? n.toLocaleString('en-US') : '—');

export function fmtBytes(bytes?: number | null, digits = 1): string {
  if (typeof bytes !== 'number' || !Number.isFinite(bytes)) return '—';
  const units = ['B', 'KB', 'MB', 'GB', 'TB'];
  let v = Math.abs(bytes);
  let i = 0;
  while (v >= 1024 && i < units.length - 1) {
    v /= 1024;
    i += 1;
  }
  const sign = bytes < 0 ? '-' : '';
  return `${sign}${v.toFixed(i === 0 ? 0 : digits)} ${units[i]}`;
}

export function fmtDuration(seconds?: number | null): string {
  if (typeof seconds !== 'number' || !Number.isFinite(seconds)) return '—';
  if (seconds < 60) return `${seconds.toFixed(seconds < 10 ? 1 : 0)} s`;
  const minutes = Math.floor(seconds / 60);
  if (minutes < 60) return `${minutes}m ${Math.round(seconds % 60)}s`;
  return `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
}

/** used/total as a percentage, or null when the pair cannot answer. */
export function percentOf(used?: number | null, total?: number | null): number | null {
  if (typeof used !== 'number' || typeof total !== 'number' || !Number.isFinite(used) || !Number.isFinite(total) || total <= 0) return null;
  return Math.max(0, Math.min(100, (used / total) * 100));
}

/** `2026-09-17T09:12:44+00:00` -> `2026-09-17 09:12`, matching ui.tsx's shortDate. */
export const fmtStamp = (iso?: string | null) => (iso ? iso.slice(0, 16).replace('T', ' ') : '—');

export function fmtRelative(iso?: string | null): string {
  if (!iso) return '—';
  const t = Date.parse(iso);
  if (!Number.isFinite(t)) return fmtStamp(iso);
  const secs = Math.max(0, Math.round((Date.now() - t) / 1000));
  if (secs < 90) return `${secs}s ago`;
  if (secs < 5400) return `${Math.round(secs / 60)}m ago`;
  if (secs < 172800) return `${Math.round(secs / 3600)}h ago`;
  return fmtStamp(iso);
}

/** Status text -> the kit's tone. Unknown statuses stay neutral, never red. */
const STATUS_TONE: Record<string, BadgeTone> = {
  backlog: 'slate',
  queued: 'slate',
  todo: 'slate',
  ready: 'blue',
  open: 'amber',
  standing: 'amber',
  review: 'amber',
  needs_human: 'amber',
  running: 'violet',
  in_progress: 'violet',
  blocked: 'red',
  budget_blocked: 'amber',
  failed: 'red',
  error: 'red',
  unhealthy: 'red',
  stopping: 'red',
  done: 'emerald',
  succeeded: 'emerald',
  success: 'emerald',
  ok: 'emerald',
  healthy: 'emerald',
  closed: 'emerald',
  cleared: 'emerald',
};

export const statusTone = (status?: string | null): BadgeTone => STATUS_TONE[(status ?? '').trim().toLowerCase()] ?? 'slate';

/** `unknown` -> `unknown`; a missing status reads as such instead of as blank. */
export const statusLabel = (status?: string | null) => (status && status.trim() ? status.replace(/_/g, ' ') : 'unknown');
