import React, { useState } from 'react';
import { RefreshCw } from 'lucide-react';
import { Badge, PanelCard } from '../../ui';
import { useAgentCapabilities } from '../../team-api';
import { DegradedNote, fmtRelative } from './common';

export function AgentTools({ profiles }: { profiles: string[] }) {
  const [selected, setSelected] = useState('harbor');
  const profile = profiles.includes(selected) ? selected : profiles[0] ?? null;
  const inventory = useAgentCapabilities(profile);
  const data = inventory.data?.data;
  const tools = data?.tools ?? [];
  const enabled = tools.filter((tool) => tool.enabled);
  const disabled = tools.filter((tool) => !tool.enabled);
  const unavailable = inventory.data?.degraded === true || data?.ok === false;
  return <PanelCard eyebrow="Capabilities" title="Agent tools" description="Check which tools are enabled for a profile, and which capabilities are still missing."
    action={<div className="flex flex-wrap gap-2"><select aria-label="Agent tool profile" value={profile ?? ''} onChange={(event) => setSelected(event.target.value)} className="action-button">{profiles.map((name) => <option key={name} value={name}>{name}</option>)}</select><button type="button" className="action-button" disabled={inventory.isFetching || !profile} onClick={() => void inventory.refetch()}><RefreshCw size={14} /> Refresh tools</button></div>}>
    {inventory.isLoading ? <p className="text-sm text-text-2">Reading the agent’s tool configuration…</p> : null}
    {unavailable ? <DegradedNote status={{ degraded: true, error: inventory.data?.error ?? 'Tool configuration could not be read.' }} what="Agent tools" /> : null}
    {data?.stale ? <p className="mb-3 text-sm text-text-2">Showing the last successful tool inventory from {fmtRelative(data.checked_at)}.</p> : null}
    {tools.length ? <>
      {disabled.some((tool) => tool.id === 'kanban') ? <div className="mb-4 border-l-2 border-warning pl-3 text-sm leading-6 text-text-2"><p className="font-medium text-text">Task management is disabled in this profile’s toolset.</p><p>The board exists, but this profile has no enabled Kanban tool for managing its tasks.</p></div> : null}
      <h3 className="text-sm font-medium text-text">Enabled ({enabled.length})</h3>
      <div className="mt-3 grid gap-x-6 sm:grid-cols-2 lg:grid-cols-3">{enabled.map((tool) => <div key={tool.id} className="flex items-center justify-between gap-2 border-b border-line-2 py-2.5 text-sm"><span className="text-text-2">{tool.label}</span><Badge label="Enabled" tone="emerald" /></div>)}</div>
      <details className="mt-4"><summary className="cursor-pointer text-sm font-medium text-text-2">Disabled ({disabled.length})</summary><div className="mt-2 grid gap-x-6 sm:grid-cols-2 lg:grid-cols-3">{disabled.map((tool) => <div key={tool.id} className="border-b border-line-2 py-2.5 text-sm text-text-2">{tool.label}</div>)}</div></details>
      <p className="mt-4 text-xs leading-5 text-text-3">CLI configuration · Checked {fmtRelative(data?.checked_at)}. Enabled tools may still need credentials or a working runtime.</p>
      <details className="mt-2 text-xs text-text-3"><summary className="cursor-pointer">Inventory source</summary><code className="mt-1 block break-words">{data?.source}</code></details>
    </> : !inventory.isLoading && !unavailable ? <p className="text-sm text-text-2">No profile tool inventory is available.</p> : null}
  </PanelCard>;
}
