/**
 * Constants and helpers for the TaskBar component.
 */
import type { TaskStatusFamily } from './task-utils';

export const PRIORITY_CONFIG: Record<string, { color: string; label: string }> = {
  high: { color: 'bg-red-500', label: 'High' },
  medium: { color: 'bg-amber-500', label: 'Medium' },
  low: { color: 'bg-green-500', label: 'Low' },
};

/** Display labels for the stored task status values (values never change —
 *  every task.md frontmatter carries them). `to_do` reads as "New". */
export const STATUS_LABELS: Record<string, string> = {
  to_do: 'New',
  in_progress: 'In progress',
  done: 'Done',
  // A delegated task's lifecycle (the task ledger).
  submitted: 'Submitted',
  working: 'Working',
  input_required: 'Needs input',
  waiting_reply: 'Waiting for reply',
  failed: 'Failed',
  canceled: 'Canceled',
};

/** A status chip's colors per bucket (see `statusFamily`): New is neutral, In progress amber,
 *  Done green — the chip shape is EntityChip's. */
export const STATUS_FAMILY_CHIP: Record<TaskStatusFamily, string> = {
  to_do: 'border border-border bg-muted/30 text-muted-foreground hover:bg-muted hover:text-foreground',
  in_progress: 'border border-amber-500/40 bg-amber-500/10 text-amber-700 hover:bg-amber-500/20 dark:text-amber-300',
  done: 'border border-emerald-500/40 bg-emerald-500/10 text-emerald-700 hover:bg-emerald-500/20 dark:text-emerald-300',
};

export function statusLabel(s?: string): string {
  return STATUS_LABELS[s ?? ''] ?? (s || 'New');
}

export function isTaskArchived(task: { status?: string; archived_at?: string | null }): boolean {
  return task.status === 'archived' || !!task.archived_at;
}
