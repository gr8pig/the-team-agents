// Team › Gates — the register of the only things that need a human.
//
// Parsed from GATES.md in the-team, which is the source of truth: each row
// says what the gate is, why a person is required, and the exact command or
// click-path that clears it. The copy button exists because the clear
// instruction is meant to be pasted into a terminal, never retyped by hand.
// This page is a register, not a control: nothing here can clear a gate.
import React from 'react';
import { Badge, OpsHeader, PanelCard, Stat } from '../../ui';
import { section, sectionStatus, useTeamGates, type TeamGate } from '../../team-api';
import { CopyButton, DegradedNote, EmptyNote, fmtInt, statusLabel, statusTone } from './common';

export function Page() {
  const gates = useTeamGates();
  const env = gates.data;
  const data = env?.data ?? null;
  const parsed = section<TeamGate[]>(data?.gates);

  const rows = parsed.ok ? parsed.data ?? [] : [];
  const byStatus = (status: string) => rows.filter((g) => (g.status ?? '').toLowerCase() === status).length;
  const open = byStatus('open');
  const standing = byStatus('standing');
  const cleared = rows.length - open - standing - byStatus('watch');

  return (
    <>
      <OpsHeader
        domain="Team"
        title="Human gates."
        description="Everything else in the platform is meant to be automatable. These rows are the exceptions, and each one carries the exact instruction that clears it — clearing happens on the VPS or in a console, by you, not by this page."
      >
        <Stat label="Gates" value={parsed.ok ? fmtInt(rows.length) : '—'} />
        <Stat label="Open" value={fmtInt(open)} />
        <Stat label="Standing" value={fmtInt(standing)} />
        <Stat label="Watch" value={fmtInt(byStatus('watch'))} />
      </OpsHeader>

      <PanelCard
        eyebrow="Register · live"
        title="Gates"
        description="Parsed from GATES.md; the clear column is the instruction verbatim, with a copy button."
      >
        <DegradedNote status={sectionStatus(parsed, env)} what="Gate register" />
        {gates.isLoading ? (
          <EmptyNote>Loading the register…</EmptyNote>
        ) : rows.length === 0 ? (
          <EmptyNote>No gates parsed — either GATES.md is empty or the collector could not read it.</EmptyNote>
        ) : (
          <ul className="space-y-3">
            {rows.map((g) => (
              <li key={g.id} className="rounded-[12px] border border-line-2 bg-surface p-4 shadow-sm">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-mono text-sm font-medium text-text">{g.id}</span>
                  <Badge label={statusLabel(g.status)} tone={statusTone(g.status)} />
                  {g.status && g.status.toLowerCase() === 'standing' ? <Badge label="owner authority, per deploy" tone="slate" /> : null}
                </div>
                <div className="mt-2 text-sm font-medium text-text">{g.gate ?? '(unnamed gate)'}</div>
                {g.why ? (
                  <p className="mt-1 text-sm text-text-2">
                    <span className="font-medium text-text">Why a human: </span>
                    {g.why}
                  </p>
                ) : null}
                {g.clear_with ? (
                  <div className="mt-3 rounded-control border border-line bg-surface-2 px-3 py-2">
                    <div className="mb-1 flex items-center justify-between gap-2">
                      <span className="text-xs font-medium uppercase tracking-[0.08em] text-text-3">Clear it with</span>
                      <CopyButton label="Copy" value={g.clear_with} />
                    </div>
                    <code className="block whitespace-pre-wrap break-words font-mono text-[12px] leading-5 text-text">{g.clear_with}</code>
                  </div>
                ) : null}
              </li>
            ))}
          </ul>
        )}
      </PanelCard>

      <PanelCard
        eyebrow="How this works"
        title="Clearing a gate is a human action"
        description="The register is read-only: it tells you what to run, and the state updates in place when the work is done."
      >
        <ul className="list-inside list-disc space-y-1.5 text-sm text-text-2">
          <li>A <span className="font-mono">standing</span> gate stays by design: owner authority is cleared per action, never once and for all.</li>
          <li>Tokens and keys go into <span className="font-mono">/srv/hermes/.env</span> (0600) on the VPS — never into this repository, this page, or a chat.</li>
          <li>When a gate is cleared, its row in <span className="font-mono">GATES.md</span> changes status; that file is the receipt, and this page simply shows it.</li>
          {cleared > 0 ? <li>This register currently reports {cleared} row{cleared === 1 ? '' : 's'} in neither open, standing nor watch state — check GATES.md if that looks wrong.</li> : null}
        </ul>
      </PanelCard>
    </>
  );
}
