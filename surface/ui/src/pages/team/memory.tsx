// Team › Memory — the Hindsight banks the profiles recall from.
//
// A number here is only as good as the bank it came from, so the table keeps
// the bank id and the last document timestamp next to the count, and the note
// below states the rule the whole platform relies on: a memory that cannot be
// traced to a document is not evidence.
import React from 'react';
import { Badge, OpsHeader, PanelCard, Stat } from '../../ui';
import { section, sectionStatus, useTeamMemory, type MemoryBank } from '../../team-api';
import { DegradedNote, EmptyNote, fmtInt, fmtRelative, fmtStamp } from './common';

export function Page() {
  const memory = useTeamMemory();
  const env = memory.data;
  const data = env?.data ?? null;
  const banks = section<MemoryBank[]>(data?.banks);

  const rows = banks.ok ? banks.data ?? [] : [];
  const facts = rows.reduce((sum, b) => sum + (typeof b.fact_count === 'number' ? b.fact_count : 0), 0);
  const documents = rows.reduce((sum, b) => sum + (typeof b.document_count === 'number' ? b.document_count : 0), 0);
  const newest = rows
    .map((b) => b.last_document_at)
    .filter((iso): iso is string => typeof iso === 'string')
    .sort()
    .at(-1);

  return (
    <>
      <OpsHeader
        domain="Team"
        title="Hindsight banks."
        description="One bank per profile, plus any machine banks you have migrated in. Facts are what the agents recall; documents are where those facts came from."
      >
        <Stat label="Banks" value={banks.ok ? fmtInt(rows.length) : '—'} />
        <Stat label="Facts" value={banks.ok ? fmtInt(facts) : '—'} />
        <Stat label="Documents" value={banks.ok ? fmtInt(documents) : '—'} />
        <Stat label="Newest document" value={newest ? fmtRelative(newest) : '—'} />
      </OpsHeader>

      <PanelCard
        eyebrow="Hindsight · live"
        title="Banks"
        description={
          data?.version
            ? `Read from the memory service's own bank registry (version ${data.version}).`
            : "Read from the memory service's own bank registry."
        }
      >
        <DegradedNote status={sectionStatus(banks, env)} what="Bank table" />
        {memory.isLoading ? (
          <EmptyNote>Loading banks…</EmptyNote>
        ) : rows.length === 0 ? (
          <EmptyNote>No banks reported — the memory service is probably not up yet (see the host and container cards on Overview).</EmptyNote>
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[32rem] border-collapse text-sm">
              <thead>
                <tr className="text-left text-xs uppercase tracking-[0.08em] text-text-3">
                  <th className="border-b border-line-2 py-2 pr-3 font-medium">Bank</th>
                  <th className="border-b border-line-2 py-2 pr-3 font-medium">Facts</th>
                  <th className="border-b border-line-2 py-2 pr-3 font-medium">Documents</th>
                  <th className="border-b border-line-2 py-2 font-medium">Last document</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((b) => (
                  <tr key={b.bank_id} className="align-top">
                    <td className="border-b border-line py-3 pr-3 font-mono text-[13px] text-text">{b.bank_id}</td>
                    <td className="border-b border-line py-3 pr-3 text-text">{fmtInt(b.fact_count)}</td>
                    <td className="border-b border-line py-3 pr-3 text-text-2">{b.document_count == null ? '—' : fmtInt(b.document_count)}</td>
                    <td className="border-b border-line py-3 text-text-2">
                      {b.last_document_at ? (
                        <span title={b.last_document_at}>
                          {fmtRelative(b.last_document_at)} <span className="text-xs text-text-3">({fmtStamp(b.last_document_at)})</span>
                        </span>
                      ) : (
                        '—'
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        <div className="mt-4 flex flex-wrap items-center gap-2">
          <Badge label={`${fmtInt(facts)} facts across ${fmtInt(rows.length)} banks`} tone="blue" />
          {data?.status ? <Badge label={data.status} tone={data.status === 'ok' ? 'emerald' : 'amber'} /> : null}
        </div>
      </PanelCard>

      <PanelCard
        eyebrow="Rule"
        title="New memories need provenance"
        description="Do not add a fact without saying where it came from."
      >
        <ul className="list-inside list-disc space-y-1.5 text-sm text-text-2">
          <li>Every new memory carries a provenance tag: the document, repository path, URL or log it was read from, plus the time it was read.</li>
          <li>A memory with no reachable source is a memory nobody can re-verify — treat it as a claim, not as evidence, and do not let it move a task or a gate.</li>
          <li>Agents record their own uncertainty in the fact text (the outreach fleet does this in its per-run notes); an aggregated number that was carried forward from an older run says so where it is written.</li>
          <li>Banks are the profiles' own recall, not a shared scratch pad: what lands in <span className="font-mono">beacon</span> is what the Beacon profile will believe later.</li>
        </ul>
      </PanelCard>
    </>
  );
}
