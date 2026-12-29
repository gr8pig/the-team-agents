import React, { useState } from 'react';
import { Plus } from 'lucide-react';
import { CopyButton } from '../team/common';
import { NewTaskSheet, type TaskDraft } from '../team/new-task';

/** Actions prepare an editable brief; creating the task remains an explicit click. */
export function OutputActions({ title, text, source, project, board = project, assignee, copyText, copyLabel = 'Copy output' }: {
  title: string; text: string; source?: string; project: string; board?: string; assignee?: string; copyText?: string; copyLabel?: string;
}) {
  const [draft, setDraft] = useState<TaskDraft | undefined>();
  const context = `${text}${source ? `\n\nSource: ${source}` : ''}`;
  return (
    <>
      <div className="flex flex-wrap items-center gap-2">
        <button type="button" className="action-button" onClick={() => setDraft({ project, assignee: assignee ?? project, title: `Follow up: ${title}`, objective: `Follow up on this output.\n\n${context}` })}><Plus size={14} /> Plan follow-up</button>
        <CopyButton value={copyText ?? context} label={copyLabel} />
      </div>
      <NewTaskSheet open={draft != null} onClose={() => setDraft(undefined)} boardOptions={[board]} defaultBoard={board} initial={draft} />
    </>
  );
}
