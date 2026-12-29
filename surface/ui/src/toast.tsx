// Toast notifications for actions that write. No context provider: a
// module-level pub/sub lets any component call useToast() while the single
// <ToastHost/> (mounted once in shell.tsx) stays in sync.
import React, { useEffect, useState } from 'react';

export type ToastTone = 'success' | 'error';
interface Toast { id: number; message: string; tone: ToastTone }

let nextId = 1;
let toasts: Toast[] = [];
const listeners = new Set<(toasts: Toast[]) => void>();

function emit() {
  for (const listener of listeners) listener(toasts);
}

function dismiss(id: number) {
  toasts = toasts.filter((t) => t.id !== id);
  emit();
}

function push(message: string, tone: ToastTone = 'success') {
  const id = nextId++;
  toasts = [...toasts, { id, message, tone }];
  emit();
  setTimeout(() => dismiss(id), 4000);
}

export function useToast() {
  return { toast: push };
}

const TONE_TEXT: Record<ToastTone, string> = { success: 'text-success', error: 'text-danger' };

export function ToastHost() {
  const [items, setItems] = useState<Toast[]>(toasts);
  useEffect(() => {
    listeners.add(setItems);
    return () => { listeners.delete(setItems); };
  }, []);

  if (items.length === 0) return null;
  return (
    <div className="fixed inset-x-0 top-0 z-50 flex flex-col items-stretch gap-2 p-3 pt-[calc(0.75rem+env(safe-area-inset-top))] sm:inset-x-auto sm:top-auto sm:bottom-4 sm:right-4 sm:items-end sm:p-0">
      {items.map((t) => (
        <div key={t.id} className="flex items-start gap-3 rounded-card border border-line-2 bg-surface px-4 py-3 text-sm shadow-lg sm:w-80">
          <span className={`flex-1 ${TONE_TEXT[t.tone]}`}>{t.message}</span>
          <button type="button" onClick={() => dismiss(t.id)} className="text-text-3 hover:text-text">×</button>
        </div>
      ))}
    </div>
  );
}
