import { useMemo, useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { ChevronDown, Sparkles } from 'lucide-react';
import { type ComputeCall, dataContext, PageId, type Task, taskAssignee, taskReporter } from '@sdk';
import { setTaskStatus } from '@src/components/conversation/task-it';
import { statusLabel } from '@src/components/task-bar/constants';
import { useTaskPeople } from '@src/components/task-bar/task-people';
import { Button } from '@src/components/ui/button';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuTrigger } from '@src/components/ui/dropdown-menu';
import { SegmentedControl } from '@src/components/ui/segmented-control';
import { KindValue } from '@src/components/value-viewer/KindValue';
import { useContacts } from '@src/components/contact-picker/use-contacts';
import { splitHelpRows, useMyVibeTasks, type VibeTaskRow } from '@src/hooks/use-my-vibe-tasks';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { ViewType } from '@src/types/ViewType';
import { recapOf, startTaskRecap } from './task-recap-call';

/**
 * My tasks — the help button's two lists at full size (`/dock/<page>/my-tasks[/open]`): what waits on me,
 * and what waits on someone else. One row per task: who opened it, its owner and its status (each a list
 * to change it), its age, and ✦ Recap. A recap is the `task-recap` block's `task.recap` value, shown and
 * acted on by that kind's viewer (`<KindValue kind="task.recap">`) — the same value anywhere it appears.
 */

/** The statuses a person picks here. */
export const PICKABLE_STATUSES = ['to_do', 'in_progress', 'waiting_reply', 'done', 'canceled'] as const;

type RecapState = { starting: true } | { error: string } | { call: ComputeCall };

function ageOf(task: Task): string {
  const created = task.created_date ? new Date(task.created_date).getTime() : NaN;
  if (Number.isNaN(created)) return '';
  const hours = Math.max(0, Math.floor((Date.now() - created) / 3_600_000));
  return hours < 48 ? `${hours}h` : `${Math.floor(hours / 24)}d`;
}

export function MyTasksView({ pointer }: { pointer?: string | null }) {
  const { t } = useLingui();
  const { navigation, currentDock } = useDockNavigation();
  const people = useTaskPeople();
  const { contacts } = useContacts();
  const { rows, incoming, local } = useMyVibeTasks();
  const tab: 'needs-me' | 'open' = pointer === 'open' ? 'open' : 'needs-me';
  /** A recap runs an agent on this machine: only where it can run one (not on the hub). */
  const canRecap = dataContext.caps.terminals;
  const page = currentDock?.page ?? PageId.DESK;

  const { needs, tracked } = useMemo(() => {
    const mine = splitHelpRows(rows, incoming, []);
    const theirs = splitHelpRows(rows, incoming, [], false);
    return { needs: [...mine.incoming, ...mine.outgoing, ...local], tracked: [...theirs.incoming, ...theirs.outgoing] };
  }, [rows, incoming, local]);
  const book = useMemo(() => contacts.map((c) => ({ email: c.email, user_id: c.user_id, name: c.name })), [contacts]);
  const shown = tab === 'open' ? tracked : needs;

  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [recaps, setRecaps] = useState<Record<string, RecapState>>({});
  const [failed, setFailed] = useState<Record<string, string>>({});

  const recap = (ids: string[]) => {
    setRecaps((r) => ({ ...r, ...Object.fromEntries(ids.map((id) => [id, { starting: true } as const])) }));
    for (const id of ids) {
      startTaskRecap(id, (call) => setRecaps((r) => ({ ...r, [id]: { call } }))).catch(
        (err: unknown) => setRecaps((r) => ({ ...r, [id]: { error: err instanceof Error ? err.message : String(err) } })),
      );
    }
  };

  /** A change from the row's own lists: owner or status, applied as it is picked. */
  const change = async (row: VibeTaskRow, update: { assignee?: string | null; status?: string }) => {
    try {
      if (update.assignee) await row.task.assign(update.assignee, { notify: !row.conversationId });
      if (update.status) await setTaskStatus(row.task, update.status);
    } catch (err) {
      setFailed((f) => ({ ...f, [row.task.id]: err instanceof Error ? err.message : String(err) }));
    }
  };

  const openRow = (row: VibeTaskRow) =>
    navigation.openDock(
      row.conversationId
        ? DockPointer.forConversation(row.conversationId)
        : DockPointer.forAssetEditorByTypeId('task', row.task.typeId),
    );

  /** Who may own a task: the people on it, me, then the address book. */
  const owners = (task: Task) => {
    const onTask = [taskReporter(task), taskAssignee(task), people.me].filter(Boolean);
    const seen = new Set<string>();
    const list = (who: { email?: string | null; user_id?: string | null; name?: string | null }[]) =>
      who.filter((p) => {
        const key = (p.email || p.user_id || '').toLowerCase();
        if (!key || seen.has(key)) return false;
        seen.add(key);
        return true;
      });
    return { onTask: list(onTask as never[]), book: list(book) };
  };

  const allChecked = shown.length > 0 && shown.every((row) => selected.has(row.task.id));
  const toggle = (id: string) =>
    setSelected((s) => {
      const next = new Set(s);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });

  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="my-tasks-view">
      <div className="flex items-center gap-2 border-b px-4 py-3">
        <div className="w-80">
          <SegmentedControl
            options={[
              ['needs-me', `${t`Needs you`} (${needs.length})`],
              ['open', `${t`Open tasks`} (${tracked.length})`],
            ]}
            value={tab}
            onChange={(next) => navigation.openPage(page, ViewType.MY_TASKS, next === 'open' ? 'open' : undefined)}
            testId="my-tasks-tab"
            className="w-full"
          />
        </div>
        {canRecap && (
          <Button
            variant="outline"
            size="sm"
            disabled={selected.size === 0}
            onClick={() => recap([...selected])}
            data-testid="my-tasks-recap-selected"
          >
            <Sparkles className="me-1 h-3.5 w-3.5" />
            <Trans>Recap selected ({selected.size})</Trans>
          </Button>
        )}
      </div>
      <div className="min-h-0 flex-1 overflow-auto px-4 py-2">
        {shown.length === 0 ? (
          <div className="px-2 py-6 text-center text-xs text-muted-foreground" data-testid="my-tasks-empty">
            {tab === 'open' ? <Trans>Nothing waits on someone else.</Trans> : <Trans>Nothing waits on you.</Trans>}
          </div>
        ) : (
          <table className="w-full text-sm">
            <thead className="text-left text-muted-foreground">
              <tr className="border-b">
                <th className="w-7 py-2">
                  <input
                    type="checkbox"
                    checked={allChecked}
                    aria-label={t`Select all`}
                    onChange={() => setSelected(allChecked ? new Set() : new Set(shown.map((row) => row.task.id)))}
                    data-testid="my-tasks-select-all"
                  />
                </th>
                <th className="py-2 font-normal"><Trans>Task</Trans></th>
                <th className="py-2 font-normal"><Trans>Opened by</Trans></th>
                <th className="py-2 font-normal"><Trans>Owner</Trans></th>
                <th className="py-2 font-normal"><Trans>Status</Trans></th>
                <th className="py-2 font-normal"><Trans>Age</Trans></th>
                <th />
              </tr>
            </thead>
            <tbody>
              {shown.map((row) => {
                const { task } = row;
                const state = recaps[task.id];
                const owner = owners(task);
                return [
                  <tr key={task.id} className="border-b" data-testid={`my-tasks-row-${task.id}`}>
                    <td className="py-2">
                      <input type="checkbox" checked={selected.has(task.id)} onChange={() => toggle(task.id)} aria-label={task.title} />
                    </td>
                    <td className="py-2">
                      <button type="button" className="text-start hover:underline" onClick={() => openRow(row)}>
                        {task.title || t`Untitled request`}
                      </button>
                    </td>
                    <td className="py-2">{people.name(taskReporter(task)) || task.sender_name || '—'}</td>
                    <td className="py-2">
                      <DropdownMenu>
                        <DropdownMenuTrigger asChild>
                          <button type="button" className="inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-xs" data-testid={`my-tasks-owner-${task.id}`}>
                            {people.name(taskAssignee(task)) || t`Nobody`}
                            <ChevronDown className="h-3 w-3" />
                          </button>
                        </DropdownMenuTrigger>
                        <DropdownMenuContent align="start" className="max-h-80 overflow-auto">
                          <DropdownMenuLabel className="text-xs text-muted-foreground"><Trans>On this task</Trans></DropdownMenuLabel>
                          {owner.onTask.map((p) => (
                            <DropdownMenuItem key={p.email || p.user_id} onSelect={() => void change(row, { assignee: p.email || p.user_id })}>
                              {people.name(p) || p.email}
                            </DropdownMenuItem>
                          ))}
                          {owner.book.length > 0 && <DropdownMenuLabel className="text-xs text-muted-foreground"><Trans>Address book</Trans></DropdownMenuLabel>}
                          {owner.book.map((p) => (
                            <DropdownMenuItem key={p.email || p.user_id} onSelect={() => void change(row, { assignee: p.email || p.user_id })}>
                              {p.name || p.email}
                            </DropdownMenuItem>
                          ))}
                          <NewOwnerItem onPick={(email) => void change(row, { assignee: email })} />
                        </DropdownMenuContent>
                      </DropdownMenu>
                    </td>
                    <td className="py-2">
                      <DropdownMenu>
                        <DropdownMenuTrigger asChild>
                          <button type="button" className="inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-xs" data-testid={`my-tasks-status-${task.id}`}>
                            {statusLabel(String(task.status))}
                            <ChevronDown className="h-3 w-3" />
                          </button>
                        </DropdownMenuTrigger>
                        <DropdownMenuContent align="start">
                          {PICKABLE_STATUSES.map((s) => (
                            <DropdownMenuItem key={s} onSelect={() => void change(row, { status: s })}>
                              {statusLabel(s)}
                            </DropdownMenuItem>
                          ))}
                        </DropdownMenuContent>
                      </DropdownMenu>
                    </td>
                    <td className="py-2 text-muted-foreground">{ageOf(task)}</td>
                    <td className="py-2 text-end">
                      {canRecap && (
                        <Button variant="outline" size="sm" className="h-6 px-2 text-xs" onClick={() => recap([task.id])} data-testid={`my-tasks-recap-${task.id}`}>
                          <Sparkles className="me-1 h-3 w-3" />
                          <Trans>Recap</Trans>
                        </Button>
                      )}
                    </td>
                  </tr>,
                  (state || failed[task.id]) && (
                    <tr key={`${task.id}-recap`}>
                      <td />
                      <td colSpan={6} className="pb-3 pt-1">
                        {failed[task.id] ? (
                          <Failure text={failed[task.id]} />
                        ) : state && 'error' in state ? (
                          <Failure text={state.error} />
                        ) : state && 'call' in state ? (
                          <Recap taskId={task.id} call={state.call} />
                        ) : (
                          <Writing />
                        )}
                      </td>
                    </tr>
                  ),
                ];
              })}
            </tbody>
          </table>
        )}
      </div>
    </div>
  );
}

/** "+ Someone new (email)" in the owner list. */
function NewOwnerItem({ onPick }: { onPick: (email: string) => void }) {
  const { t } = useLingui();
  const [email, setEmail] = useState('');
  return (
    <div className="flex gap-1 px-2 py-1.5" onKeyDown={(e) => e.stopPropagation()}>
      <input
        className="min-w-0 flex-1 rounded border bg-background px-2 py-0.5 text-xs"
        placeholder={t`+ Someone new (email)`}
        value={email}
        onChange={(e) => setEmail(e.target.value)}
        onKeyDown={(e) => e.key === 'Enter' && email.includes('@') && onPick(email.trim())}
      />
    </div>
  );
}

function Writing() {
  return (
    <div className="text-xs text-muted-foreground">
      <Trans>Writing the recap…</Trans>
    </div>
  );
}

function Failure({ text }: { text: string }) {
  return <div className="rounded-md border border-destructive/60 bg-destructive/10 px-3 py-2 text-xs">{text}</div>;
}

/** One task's recap call: writing while the agent works, then its `task.recap` through the kind's viewer. */
function Recap({ taskId, call }: { taskId: string; call: ComputeCall }) {
  const got = recapOf(call);
  if (!got) return <Writing />;
  if ('error' in got) return <Failure text={got.error} />;
  if ((got.value as { task?: string }).task !== taskId) return <Failure text={`The recap is of another task, not ${taskId}.`} />;
  return (
    <div className="rounded-md border bg-muted/40 px-3 py-2" data-testid={`my-tasks-recapped-${taskId}`}>
      <KindValue kind="task.recap" value={got.value} testId={`my-tasks-recap-value-${taskId}`} />
    </div>
  );
}
