// Primitives styled on the design tokens in styles.css, shared by every page.
import React, { createContext, useContext } from 'react';
import { modeLabel, type SurfaceMode } from './mode';

export type BadgeTone = 'slate' | 'blue' | 'emerald' | 'amber' | 'red' | 'violet';

// Status colour pairs are the kit's "Secondary" swatches (text on tint).
const badgeTone: Record<BadgeTone, string> = {
  slate: 'bg-surface-2 border-line text-text',
  blue: 'bg-[#EAF4FF] border-transparent text-[#1265C5]',
  emerald: 'bg-[#E5F8E8] border-transparent text-[#187F43]',
  amber: 'bg-[#FFF9E5] border-transparent text-[#946500]',
  red: 'bg-[#FFE8EA] border-transparent text-[#DE1F35]',
  violet: 'bg-[#F2ECFF] border-transparent text-[#6D39E4]',
};

export function Badge({ label, tone = 'slate' }: { label: string; tone?: BadgeTone }) {
  return <span className={`inline-flex items-center rounded-chip border px-1.5 py-0.5 text-xs font-medium leading-4 ${badgeTone[tone]}`}>{label}</span>;
}

/** The surface mode the Shell derives from the pathname. OpsHeader reads it so a
 *  page that passes no `mode` of its own still renders the truthful badge; a page rendered
 *  outside the Shell falls back to `unknown`, which is rendered as no badge at all. */
export const SurfaceModeContext = createContext<SurfaceMode>('unknown');

export function useSurfaceMode(): SurfaceMode {
  return useContext(SurfaceModeContext);
}

export function PanelCard({ eyebrow, title, description, action, children }: { eyebrow: string; title: string; description?: string; action?: React.ReactNode; children?: React.ReactNode }) {
  return (
    <section className="min-w-0 rounded-card border border-line-2 bg-surface p-5 shadow-sm sm:p-6">
      <div className="text-xs font-medium uppercase tracking-[0.1em] text-text-3">{eyebrow}</div>
      <h2 className="mt-1 text-base font-medium leading-[21px] text-text">{title}</h2>
      {description ? <p className="mt-1 max-w-3xl text-sm text-text-2">{description}</p> : null}
      {action ? <div className="mt-4">{action}</div> : null}
      {children ? <div className="mt-5">{children}</div> : null}
    </section>
  );
}

/** Page header. */
export function OpsHeader({ domain, title, description, mode, children }: { domain: string; title: string; description: string; mode?: SurfaceMode; children?: React.ReactNode }) {
  const badge = modeLabel(mode ?? useSurfaceMode());
  return (
    <section className="min-w-0 rounded-card border border-line-2 bg-surface p-5 shadow-sm sm:p-7">
      <div className="flex flex-wrap items-center gap-2">
        <Badge label={domain} tone="blue" />
        {badge ? <Badge label={badge.label} tone={badge.tone} /> : null}
      </div>
      <h1 className="mt-3 text-[22px] font-medium leading-[29px] text-text">{title}</h1>
      <p className="mt-2 max-w-3xl text-sm text-text-2">{description}</p>
      {children ? <div className="mt-6 grid grid-cols-2 gap-3 lg:grid-cols-4">{children}</div> : null}
    </section>
  );
}

export function Stat({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="min-w-0 border-l-2 border-line-2 pl-3 py-1">
      <div className="text-xs uppercase tracking-[0.08em] text-text-3">{label}</div>
      <div className="mt-1 break-words text-base font-medium text-text">{value}</div>
    </div>
  );
}

export function ErrorBox({ title, description }: { title: string; description: string }) {
  return (
    <div className="rounded-control border border-[#FFE8EA] bg-[#FFE8EA]/40 p-4 text-sm">
      <div className="font-medium text-[#DE1F35]">{title}</div>
      <div className="mt-1 text-text-2">{description}</div>
    </div>
  );
}

export function Skeleton() {
  return <div className="h-24 animate-pulse rounded-[12px] border border-line bg-surface-2" />;
}
