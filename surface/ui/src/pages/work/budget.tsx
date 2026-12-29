import React, { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';
import { PanelCard, Stat } from '../../ui';
import { saveTeamBudgets, useTeamBudgets, useTeamUsage, type BudgetConfig, type RunBudget, type RunCost, type RunUsage } from '../../team-api';

export function usd(value?: number | null) {
  return typeof value === 'number' && Number.isFinite(value) ? `$${value.toFixed(4)}` : 'Unavailable';
}

export function RunUsagePanel({ usage, cost, budget }: { usage?: RunUsage | null; cost?: RunCost | null; budget?: RunBudget | null }) {
  return <PanelCard eyebrow="Usage" title="Usage and cost" description="Meters from this runner job. Memory service and Hermes activity are accounted separately.">
    <div className="flex flex-wrap gap-6">
      <Stat label={cost?.status === 'estimated' ? 'Estimated cost' : 'Reported cost'} value={usd(cost?.amount_usd)} />
      <Stat label="Input tokens" value={usage?.input_tokens?.toLocaleString() ?? 'Unavailable'} />
      <Stat label="Cached input" value={usage?.cached_input_tokens?.toLocaleString() ?? 'Unavailable'} />
      <Stat label="Output tokens" value={usage?.output_tokens?.toLocaleString() ?? 'Unavailable'} />
      <Stat label="Run cap" value={budget?.max_cost_usd != null ? usd(budget.max_cost_usd) : 'Not set'} />
    </div>
    {!usage || usage.status === 'unavailable' ? <p className="mt-3 text-sm text-text-2">This run has no token receipt. Missing usage does not mean zero spend.</p> : null}
    {usage?.status === 'partial' ? <p className="mt-3 text-sm text-warning">Token counts cover completed turns only; the final turn may have incurred additional spend.</p> : null}
    {cost?.status === 'estimated' ? <p className="mt-3 text-xs text-text-2">Token estimate using {cost.rate_card ?? 'the configured rate card'}. Actual billing can differ.</p> : null}
    {budget?.reconciled_by ? <p className="mt-3 text-xs text-text-2">Cost reconciled by an operator.</p> : null}
    {budget?.enforcement === 'admission_only' ? <p className="mt-3 text-sm text-text-2">This engine uses budget admission. It can exceed its reservation while running; further work is then blocked.</p> : null}
    {budget?.enforcement === 'cli_estimate' ? <p className="mt-3 text-sm text-text-2">The engine stops at its estimated USD cap. An in-flight API call can pass the cap.</p> : null}
    {budget?.status === 'blocked' || budget?.status === 'unknown' || budget?.exceeded ? <p role="status" className="mt-3 text-sm text-danger">{budget.reason ?? (budget.exceeded ? 'This run exceeded its cap. Review the receipt before starting more work.' : 'Cost is unavailable. The full reservation is retained until reconciled.')}</p> : null}
  </PanelCard>;
}

export function BudgetPanel({ project = null }: { project?: string | null }) {
  const budgets = useTeamBudgets(project);
  const usage = useTeamUsage(project);
  const [editing, setEditing] = useState(false);
  const data = budgets.data?.data;
  const balance = data?.global;
  const projectBalance = data?.projects?.find((p) => p.project === project);
  return <PanelCard eyebrow="Runner budget" title="Daily usage and budget" description="All runner projects share the daily ceiling. Active runs and unresolved receipts keep their reservations."
    action={data?.config ? <button type="button" className="action-button" onClick={() => setEditing(!editing)}>{editing ? 'Close controls' : 'Budget controls'}</button> : undefined}>
    {budgets.isLoading ? <p className="text-sm text-text-2">Loading budget…</p> : !balance || data?.ok === false ? <p role="status" className="text-sm text-danger">Budget status unavailable: {budgets.data?.error ?? data?.error ?? 'No budget policy is installed.'}</p> : <>
      <div className="flex flex-wrap gap-6">
        <Stat label="Shared daily limit" value={usd(balance.limit_usd)} />
        <Stat label="Recorded spend" value={usd(balance.spent_usd)} />
        <Stat label="Reserved" value={usd(balance.reserved_usd)} />
        <Stat label="Available" value={usd(balance.remaining_usd)} />
      </div>
      <p role="status" className={`mt-3 text-sm ${balance.exhausted ? 'text-danger' : 'text-text-2'}`}>{!data.config?.enabled ? 'Enforcement is disabled.' : balance.exhausted ? 'Budget is fully spent or reserved. Queued work waits for available budget.' : 'Budget is available for new runner jobs.'} Resets {new Date(balance.resets_at).toLocaleString('en-GB', { timeZone: data.config?.timezone })} ({data.config?.timezone}).</p>
      {balance.unknown_runs > 0 ? <p className="mt-2 text-sm text-danger">{balance.unknown_runs} run(s) have unresolved costs. Their reservations remain charged across daily resets.</p> : null}
      {projectBalance ? <p className="mt-2 text-sm text-text-2">{project}: {usd(projectBalance.remaining_usd)} available of {usd(projectBalance.limit_usd)} per day.</p> : null}
      {usage.data?.data?.ok && <p className="mt-2 text-sm text-text-2">{usage.data.data.runs} runs today · {usage.data.data.input_tokens?.toLocaleString()} input / {usage.data.data.output_tokens?.toLocaleString()} output tokens · {usage.data.data.unpriced_runs} run(s) without a complete cost receipt.</p>}
      {usage.data?.data?.ok === false || usage.data?.degraded ? <p className="mt-2 text-sm text-danger">Usage totals are unavailable.</p> : null}
      <p className="mt-2 text-xs text-text-2">Recorded spend includes token estimates. These controls cover runner jobs; Hermes and the memory service have separate spend paths.</p>
      {editing && data.config ? <BudgetEditor config={data.config} project={project} onSaved={() => setEditing(false)} /> : null}
    </>}
  </PanelCard>;
}

function BudgetEditor({ config, project, onSaved }: { config: BudgetConfig; project: string | null; onSaved: () => void }) {
  const client = useQueryClient();
  const [enabled, setEnabled] = useState(config.enabled);
  const [daily, setDaily] = useState(String(config.daily_usd));
  const [perRun, setPerRun] = useState(String(config.per_run_usd));
  const [projectDaily, setProjectDaily] = useState(String(project ? config.projects[project]?.daily_usd ?? config.project_daily_usd : config.project_daily_usd));
  const [error, setError] = useState('');
  const [saving, setSaving] = useState(false);
  return <form className="mt-4 border-t border-line pt-4" onSubmit={async (event) => {
    event.preventDefault();
    const values = [daily, perRun, projectDaily].map(Number);
    if ([daily, perRun, projectDaily].some((v) => !v.trim()) || values.some((v) => !Number.isFinite(v) || v < 0)) { setError('Enter a non-negative USD amount for each limit.'); return; }
    setSaving(true); setError('');
    const next = { ...config, enabled, daily_usd: values[0], per_run_usd: values[1], ...(project ? { projects: { ...config.projects, [project]: { ...config.projects[project], daily_usd: values[2] } } } : { project_daily_usd: values[2] }) };
    const result = await saveTeamBudgets(next);
    setSaving(false);
    if (result.degraded || result.data?.ok !== true) { setError(result.error ?? result.data?.error ?? 'Budget settings could not be saved.'); return; }
    await client.invalidateQueries({ queryKey: ['team', 'budgets'] });
    onSaved();
  }}>
    <label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} /> Enforce budget admission</label>
    <div className="mt-3 grid gap-3 sm:grid-cols-3">
      {[['Shared daily USD', daily, setDaily], ['Per-run USD', perRun, setPerRun], [project ? `${project} daily USD` : 'Default project daily USD', projectDaily, setProjectDaily]].map(([label, value, setter]) => <label key={String(label)} className="text-sm text-text-2">{String(label)}<input type="number" min="0" step="0.01" required value={String(value)} onChange={(e) => (setter as (value: string) => void)(e.target.value)} className="mt-1 block w-full rounded-control border border-line-2 bg-surface px-3 py-2 text-text" /></label>)}
    </div>
    <p className="mt-2 text-xs text-text-2">Changes apply to new admissions. Existing reservations remain charged. Set a limit to zero to stop new jobs.</p>
    {error ? <p role="alert" className="mt-2 text-sm text-danger">{error}</p> : null}
    <button type="submit" disabled={saving} className="btn-primary mt-3 rounded-control px-4 py-2 text-sm">{saving ? 'Saving…' : 'Save budget'}</button>
  </form>;
}
