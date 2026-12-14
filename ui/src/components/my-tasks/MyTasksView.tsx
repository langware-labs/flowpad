import { useMemo, useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { ChevronDown, Pencil, Sparkles } from 'lucide-react';
import { PageId, type Task, taskAssignee, taskReporter } from '@sdk';
import apiClient from '@sdk/client';
import { sendReply } from '@sdk/entities/notifications';
import { setTaskStatus } from '@src/components/conversation/task-it';
import { RecapSummary } from '@src/components/session-recap/SessionRecap';
import { statusLabel } from '@src/components/task-bar/constants';
import { useTaskPeople } from '@src/components/task-bar/task-people';
import { Button } from '@src/components/ui/button';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuTrigger } from '@src/components/ui/dropdown-menu';
import { HoverCard, HoverCardContent, HoverCardTrigger } from '@src/components/ui/hover-card';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { SegmentedControl } from '@src/components/ui/segmented-control';
import { Textarea } from '@src/components/ui/textarea';
import { useContacts } from '@src/components/contact-picker/use-contacts';
import { splitHelpRows, useMyVibeTasks, type VibeTaskRow } from '@src/hooks/use-my-vibe-tasks';
import { DockPointer } from '@src/navigation/DockPointer';
import { isHubOnly } from '@src/navigation/hub-runtime';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { ViewType } from '@src/types/ViewType';

/**
 * My tasks — the help button's two lists at full size (`/dock/<page>/my-tasks[/open]`): what waits on me,
 * and what waits on someone else. One row per task: who opened it, its owner and its status (each a list
 * to change it), its age, and ✦ Recap. A recap is one line plus up to three ACTIONS; an action is one click
 * that applies up to three updates — a message in the task's conversation, a new owner, a new status —
 * reviewed on its hover card and changed with ✎ before Update.
 */

/** A `task.recap.action` value (flow_sdk/schema/data_spec/task_recap_spec.py). */
export interface TaskAction {
  label: string;
  message?: string | null;
  assignee?: string | null;
  status?: string | null;
}
interface TaskRecap {
  summary: string;
  actions: TaskAction[];
}
type RecapState = { loading: true } | { error: string } | TaskRecap;

/** The statuses a person picks here. */
export const PICKABLE_STATUSES = ['to_do', 'in_progress', 'waiting_reply', 'done', 'canceled'] as const;

/** Apply an action's parts in order: say it, hand it over, move it. Returns what Undo puts back. */
export async function applyTaskAction(row: VibeTaskRow, action: TaskAction): Promise<{ assignee: string | null; status: string }> {
  const before = { assignee: taskAssignee(row.task)?.email ?? null, status: String(row.task.status) };
  if (action.message && row.conversationId) await sendReply({ conversationId: row.conversationId }, action.message);
  if (action.assignee) await row.task.assign(action.assignee, { notify: !row.conversationId });
  if (action.status) await setTaskStatus(row.task, action.status);
  return before;
}

/** A copy of `record` without `key`. */
const omit = <T,>(record: Record<string, T>, key: string): Record<string, T> =>
  Object.fromEntries(Object.entries(record).filter(([k]) => k !== key));

function ageOf(task: Task): string {
  const created = task.created_date ? new Date(task.created_date).getTime() : NaN;
  if (Number.isNaN(created)) return '';
  const hours = Math.max(0, Math.floor((Date.now() - created) / 3_600_000));
  return hours < 48 ? `${hours}h` : `${Math.floor(hours / 24)}d`;
}

export function MyTasksView({ pointer }: { pointer?: string | null }) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const people = useTaskPeople();
  const { contacts } = useContacts();
  const { rows, incoming, local } = useMyVibeTasks();
  const tab: 'needs-me' | 'open' = pointer === 'open' ? 'open' : 'needs-me';
  const hubOnly = isHubOnly();
  const page = hubOnly ? PageId.HUB : PageId.DESK;

  const { needs, tracked } = useMemo(() => {
    const mine = splitHelpRows(rows, incoming, []);
    const theirs = splitHelpRows(rows, incoming, [], false);
    return { needs: [...mine.incoming, ...mine.outgoing, ...local], tracked: [...theirs.incoming, ...theirs.outgoing] };
  }, [rows, incoming, local]);
  const book = useMemo(() => contacts.map((c) => ({ email: c.email, user_id: c.user_id, name: c.name })), [contacts]);
  const shown = tab === 'open' ? tracked : needs;

  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [recaps, setRecaps] = useState<Record<string, RecapState>>({});
  const [done, setDone] = useState<Record<string, { text: string; undo: () => Promise<void> }>>({});
  const [failed, setFailed] = useState<Record<string, string>>({});

  const recap = async (ids: string[]) => {
    setRecaps((r) => ({ ...r, ...Object.fromEntries(ids.map((id) => [id, { loading: true } as const])) }));
    try {
      const data = await apiClient.post<Record<string, RecapState>>('/api/v1/tasks/recap', { task_ids: ids });
      setRecaps((r) => ({ ...r, ...data }));
    } catch (err) {
      const error = err instanceof Error ? err.message : String(err);
      setRecaps((r) => ({ ...r, ...Object.fromEntries(ids.map((id) => [id, { error }])) }));
    }
  };

  const run = async (row: VibeTaskRow, action: TaskAction) => {
    const id = row.task.id;
    try {
      const before = await applyTaskAction(row, action);
      const parts = [
        action.message && t`said in the conversation`,
        action.assignee && t`assigned to ${people.name({ email: action.assignee }) || action.assignee}`,
        action.status && `${statusLabel(before.status)} → ${statusLabel(action.status)}`,
      ].filter(Boolean);
      const undo = async () => {
        await applyTaskAction(row, {
          label: 'Undo',
          assignee: action.assignee && before.assignee ? before.assignee : null,
          status: action.status ? before.status : null,
        });
        setDone((d) => omit(d, id));
      };
      setDone((d) => ({ ...d, [id]: { text: `${action.label}: ${parts.join(' · ')}`, undo } }));
      setRecaps((r) => omit(r, id));
    } catch (err) {
      setFailed((f) => ({ ...f, [id]: err instanceof Error ? err.message : String(err) }));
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
        {!hubOnly && (
          <Button
            variant="outline"
            size="sm"
            disabled={selected.size === 0}
            onClick={() => void recap([...selected])}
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
                            <DropdownMenuItem key={p.email || p.user_id} onSelect={() => void run(row, { label: t`Owner`, assignee: p.email || p.user_id })}>
                              {people.name(p) || p.email}
                            </DropdownMenuItem>
                          ))}
                          {owner.book.length > 0 && <DropdownMenuLabel className="text-xs text-muted-foreground"><Trans>Address book</Trans></DropdownMenuLabel>}
                          {owner.book.map((p) => (
                            <DropdownMenuItem key={p.email || p.user_id} onSelect={() => void run(row, { label: t`Owner`, assignee: p.email || p.user_id })}>
                              {p.name || p.email}
                            </DropdownMenuItem>
                          ))}
                          <NewOwnerItem onPick={(email) => void run(row, { label: t`Owner`, assignee: email })} />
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
                            <DropdownMenuItem key={s} onSelect={() => void run(row, { label: t`Status`, status: s })}>
                              {statusLabel(s)}
                            </DropdownMenuItem>
                          ))}
                        </DropdownMenuContent>
                      </DropdownMenu>
                    </td>
                    <td className="py-2 text-muted-foreground">{ageOf(task)}</td>
                    <td className="py-2 text-end">
                      {!hubOnly && (
                        <Button variant="outline" size="sm" className="h-6 px-2 text-xs" onClick={() => void recap([task.id])} data-testid={`my-tasks-recap-${task.id}`}>
                          <Sparkles className="me-1 h-3 w-3" />
                          <Trans>Recap</Trans>
                        </Button>
                      )}
                    </td>
                  </tr>,
                  (state || done[task.id] || failed[task.id]) && (
                    <tr key={`${task.id}-recap`}>
                      <td />
                      <td colSpan={6} className="pb-3 pt-1">
                        {done[task.id] ? (
                          <div className="text-xs text-muted-foreground" data-testid={`my-tasks-done-${task.id}`}>
                            ✓ {done[task.id].text}{' '}
                            <button type="button" className="underline" onClick={() => void done[task.id].undo()}>
                              <Trans>Undo</Trans>
                            </button>{' '}
                            <span className="opacity-70"><Trans>(a sent message stays sent)</Trans></span>
                          </div>
                        ) : failed[task.id] ? (
                          <div className="rounded-md border border-destructive bg-destructive/10 px-3 py-2 text-xs">{failed[task.id]}</div>
                        ) : state && 'loading' in state ? (
                          <div className="text-xs text-muted-foreground"><Trans>Writing the recap…</Trans></div>
                        ) : state && 'error' in state ? (
                          <div className="rounded-md border border-destructive bg-destructive/10 px-3 py-2 text-xs">{state.error}</div>
                        ) : state ? (
                          <div className="rounded-md border bg-muted/40 px-3 py-2" data-testid={`my-tasks-recapped-${task.id}`}>
                            <RecapSummary summary={state.summary} />
                            <div className="mt-2 flex flex-wrap gap-2">
                              {state.actions.map((action) => (
                                <ActionButton key={action.label} action={action} row={row} owners={owner} name={people.name} onRun={(a) => void run(row, a)} />
                              ))}
                            </div>
                          </div>
                        ) : null}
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

type Person = { email?: string | null; user_id?: string | null; name?: string | null };

/** One action: its label and what it touches; the card on hover; ✎ the same card, editable. */
function ActionButton({
  action,
  row,
  owners,
  name,
  onRun,
}: {
  action: TaskAction;
  row: VibeTaskRow;
  owners: { onTask: Person[]; book: Person[] };
  name: (who: Person | null | undefined) => string;
  onRun: (action: TaskAction) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<TaskAction>(action);
  const icons = [action.message && '💬', action.assignee && '👤', action.status && '◐'].filter(Boolean).join('');
  return (
    <span className="inline-flex items-stretch rounded-md border text-xs" data-testid="my-tasks-action">
      <HoverCard openDelay={150}>
        <HoverCardTrigger asChild>
          <button type="button" className="px-2 py-0.5 hover:bg-accent" onClick={() => onRun(action)}>
            {action.label} <span className="ms-1 text-muted-foreground">{icons}</span>
          </button>
        </HoverCardTrigger>
        <HoverCardContent align="start" className="w-96">
          <ActionCard action={action} hasConversation={!!row.conversationId} name={name} />
        </HoverCardContent>
      </HoverCard>
      <Popover open={editing} onOpenChange={(open) => (setEditing(open), open && setDraft(action))}>
        <PopoverTrigger asChild>
          <button type="button" className="border-s px-1.5 text-muted-foreground hover:bg-accent" aria-label="Edit this action" data-testid="my-tasks-action-edit">
            <Pencil className="h-3 w-3" />
          </button>
        </PopoverTrigger>
        <PopoverContent align="start" className="w-96">
          <ActionCard
            action={draft}
            hasConversation={!!row.conversationId}
            name={name}
            owners={[...owners.onTask, ...owners.book]}
            onChange={setDraft}
          />
          <div className="mt-2 flex justify-end gap-2">
            <Button variant="outline" size="sm" onClick={() => setEditing(false)}>
              <Trans>Cancel</Trans>
            </Button>
            <Button
              size="sm"
              onClick={() => {
                setEditing(false);
                onRun(draft);
              }}
              data-testid="my-tasks-action-update"
            >
              <Trans>Update</Trans>
            </Button>
          </div>
        </PopoverContent>
      </Popover>
    </span>
  );
}

/** What an action does: 💬 Message, 👤 Assign to, ◐ Status — read-only, or editable with `onChange`. */
function ActionCard({
  action,
  hasConversation,
  name,
  owners,
  onChange,
}: {
  action: TaskAction;
  hasConversation: boolean;
  name: (who: Person | null | undefined) => string;
  owners?: Person[];
  onChange?: (action: TaskAction) => void;
}) {
  const { t } = useLingui();
  const none = <span className="text-muted-foreground">{t`No change`}</span>;
  const line = (label: string, value: React.ReactNode) => (
    <div className="flex gap-3 py-1">
      <div className="w-24 shrink-0 text-xs text-muted-foreground">{label}</div>
      <div className="min-w-0 flex-1 text-xs">{value}</div>
    </div>
  );
  const select = (value: string, options: [string, string][], set: (v: string) => void) => (
    <select className="rounded-md border bg-background px-2 py-0.5 text-xs" value={value} onChange={(e) => set(e.target.value)}>
      <option value="">{t`No change`}</option>
      {options.map(([v, label]) => (
        <option key={v} value={v}>
          {label}
        </option>
      ))}
    </select>
  );
  return (
    <div data-testid="my-tasks-action-card">
      <div className="mb-1 text-sm font-medium">{action.label}</div>
      {line(
        t`💬 Message`,
        onChange ? (
          hasConversation ? (
            <Textarea rows={3} className="text-xs" value={action.message ?? ''} onChange={(e) => onChange({ ...action, message: e.target.value || null })} />
          ) : (
            <span className="text-muted-foreground">{t`This task has no conversation`}</span>
          )
        ) : action.message ? (
          `“${action.message}”`
        ) : (
          none
        ),
      )}
      {line(
        t`👤 Assign to`,
        onChange
          ? select(
              action.assignee ?? '',
              (owners ?? []).map((p) => [p.email || p.user_id || '', name(p) || p.email || '']),
              (v) => onChange({ ...action, assignee: v || null }),
            )
          : action.assignee
            ? name({ email: action.assignee }) || action.assignee
            : none,
      )}
      {line(
        t`◐ Status`,
        onChange
          ? select(action.status ?? '', PICKABLE_STATUSES.map((s) => [s, statusLabel(s)]), (v) => onChange({ ...action, status: v || null }))
          : action.status
            ? statusLabel(action.status)
            : none,
      )}
      {!onChange && <div className="mt-1 text-[11px] text-muted-foreground">{t`One click does all of it · ✎ to change`}</div>}
    </div>
  );
}
