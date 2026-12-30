import { useMemo, useState } from 'react';
import { PersonCard, ContactName } from '@src/components/contacts/ContactName';
import { canOpenContact, type PersonRef } from '@src/components/contacts/person';
import { Plural, Trans, useLingui } from '@lingui/react/macro';
import { ChevronDown, Sparkles } from 'lucide-react';
import { AgenticProcess, dataContext, PageId, type Task, taskAssignee, taskReporter, type TaskSavedRecap } from '@sdk';
import { setTaskStatus } from '@src/components/conversation/task-it';
import { statusLabel } from '@src/components/task-bar/constants';
import { useTaskPeople } from '@src/components/task-bar/task-people';
import { PICKABLE_STATUSES } from '@src/components/task-bar/task-utils';
import { Button } from '@src/components/ui/button';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuLabel, DropdownMenuTrigger } from '@src/components/ui/dropdown-menu';
import { SegmentedControl } from '@src/components/ui/segmented-control';
import { KindValue } from '@src/components/value-viewer/KindValue';
import { useContacts } from '@src/components/contact-picker/use-contacts';
import { useEntityBatch } from '@src/components/entity-batch/EntityBatchHydrator';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { HelpRequestList } from '@src/components/help/MyHelpRequests';
import { useMyRequests } from '@src/hooks/use-my-requests';
import { type VibeTaskRow } from '@src/hooks/use-my-vibe-tasks';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { formatTimeAgo } from '@src/utils/format-time-ago';
import { ViewType } from '@src/types/ViewType';
import { needsRecap, type RecapReason, type RecapState, recapState } from './recap-state';
import { useIsMobile } from '@src/hooks/use-mobile';
import { MobileTasks, NewTaskDialog } from './MobileTasks';
import { useRecapCalls } from './use-recap-calls';

/**
 * My tasks — the help button's two lists at full size (`/dock/<page>/my-tasks[/open]`): what waits on me,
 * and what waits on someone else. One row per task: who opened it, its owner and its status (each a list
 * to change it), the session working on it, its age, and its last recap (`Task.recap`), kept by the backend and shown by the `task.recap`
 * kind's viewer. A recap the task has moved past says what moved and offers no actions; only a click recaps again.
 * A desk ticket with no task here is listed under the open ones, so the number is the button's (`useMyRequests`).
 */

/** How long ago `when` was: `3h`, `2d`. */
function ageOf(when: Date | string | null | undefined): string {
  const then = when ? new Date(when).getTime() : NaN;
  if (Number.isNaN(then)) return '';
  const hours = Math.max(0, Math.floor((Date.now() - then) / 3_600_000));
  return hours < 48 ? `${hours}h` : `${Math.floor(hours / 24)}d`;
}

/** The session working on a task: the one I started for it, else the one in its context. */
export function taskSessionId(task: Task): string | null {
  return task.my_process_id || task.firstContextOfType(AgenticProcess.type)?.id || null;
}

const NO_ROWS: VibeTaskRow[] = [];

export function MyTasksView({ pointer }: { pointer?: string | null }) {
  const { t } = useLingui();
  const { navigation, currentDock } = useDockNavigation();
  const people = useTaskPeople();
  const { contacts } = useContacts();
  const { needs, tracked, tickets, openCount, loading, failed: loadFailed } = useMyRequests();
  const mobile = useIsMobile();
  const [creating, setCreating] = useState(false);
  const tab: 'needs-me' | 'open' = pointer === 'open' ? 'open' : 'needs-me';
  /** A recap runs an agent on this machine: only where it can run one (not on the hub). */
  const canRecap = dataContext.caps.terminals;
  const page = currentDock?.page ?? PageId.DESK;

  const book = useMemo(() => contacts.map((c) => ({ email: c.email, user_id: c.user_id, name: c.name })), [contacts]);
  const shown = mobile ? NO_ROWS : tab === 'open' ? tracked : needs;
  const ticketList = tickets.length > 0 && (
    <HelpRequestList rows={tickets} onOpen={(row) => navigation.openDock(DockPointer.forConversation(row.conversation_id))} />
  );

  const sessionIds = useMemo(() => shown.map((row) => taskSessionId(row.task)).filter((id): id is string => !!id), [shown]);
  const sessions = useEntityBatch<AgenticProcess>(AgenticProcess.type, sessionIds);
  const sessionOf = (task: Task) => sessions.find((s) => s.id === taskSessionId(task));
  const SessionIcon = iconForType(AgenticProcess.type);

  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [contactCard, setContactCard] = useState<PersonRef | null>(null);
  const [failed, setFailed] = useState<Record<string, string>>({});
  /** Asked for here, until the task names the run. */
  const [starting, setStarting] = useState<Set<string>>(new Set());
  const calls = useRecapCalls(useMemo(() => shown.map((row) => row.task), [shown]));
  const stateOf = ({ task, messages }: VibeTaskRow): RecapState =>
    starting.has(task.id) ? { state: 'updating' } : recapState(task, messages, calls[task.recap_call ?? '']);
  const needed = shown.filter((row) => needsRecap(stateOf(row)));
  const picked = shown.filter((row) => selected.has(row.task.id));

  const recap = (rows: VibeTaskRow[]) => {
    const ids = rows.map((row) => row.task.id);
    setStarting((s) => new Set([...s, ...ids]));
    setFailed((f) => Object.fromEntries(Object.entries(f).filter(([id]) => !ids.includes(id))));
    setSelected(new Set());
    for (const { task } of rows) {
      task
        .startRecap()
        .catch((err: unknown) => setFailed((f) => ({ ...f, [task.id]: err instanceof Error ? err.message : String(err) })))
        .finally(() => setStarting((s) => new Set([...s].filter((id) => id !== task.id))));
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

  /** A row opens its task. The hub keeps no task file, so its task page is empty: there it opens the conversation. */
  const openRow = (row: VibeTaskRow) =>
    navigation.openDock(
      page === PageId.HUB && row.conversationId
        ? DockPointer.forConversation(row.conversationId)
        : DockPointer.forTasks(row.task.id),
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

  const dialog = creating && <NewTaskDialog onClose={() => setCreating(false)} />;
  if (mobile) {
    return (
      <>
        {dialog}
        <MobileTasks
          pointer={pointer}
          needs={needs}
          tracked={tracked}
          tickets={ticketList}
          openCount={openCount}
          people={people}
          loading={loading}
          failed={loadFailed}
          onCreate={() => setCreating(true)}
        />
      </>
    );
  }

  const desktop = (
    <div className="flex h-full min-h-0 flex-col" data-testid="my-tasks-view">
      <div className="flex items-center gap-2 border-b px-4 py-3">
        <div className="w-80">
          <SegmentedControl
            options={[
              ['needs-me', `${t`Needs you`} (${needs.length})`],
              ['open', `${t`Open tasks`} (${openCount})`],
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
            disabled={!picked.length && !needed.length}
            onClick={() => recap(picked.length ? picked : needed)}
            data-testid="my-tasks-recap-selected"
          >
            <Sparkles className="me-1 h-3.5 w-3.5" />
            {picked.length ? <Trans>Recap selected ({picked.length})</Trans> : <Trans>Update recaps ({needed.length})</Trans>}
          </Button>
        )}
      </div>
      <div className="min-h-0 flex-1 overflow-auto px-4 py-2">
        {(tab === 'open' ? openCount : needs.length) === 0 && (
          <div className="px-2 py-6 text-center text-xs text-muted-foreground" data-testid="my-tasks-empty">
            {tab === 'open' ? <Trans>Nothing waits on someone else.</Trans> : <Trans>Nothing waits on you.</Trans>}
          </div>
        )}
        {shown.length > 0 && (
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
                <th className="py-2 font-normal"><Trans>Session</Trans></th>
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
                const state = stateOf(row);
                const owner = owners(task);
                const session = sessionOf(task);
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
                    <td className="max-w-56 py-2 pe-3">
                      {session ? (
                        <button
                          type="button"
                          className="flex max-w-full items-center gap-1 text-start text-muted-foreground hover:text-foreground hover:underline"
                          title={t`Open session`}
                          onClick={() => navigation.openDock(DockPointer.forSession(session.id))}
                          data-testid={`my-tasks-session-${task.id}`}
                        >
                          <SessionIcon className="h-3.5 w-3.5 shrink-0" />
                          <span className="truncate">{session.name?.trim() || t`Session`}</span>
                        </button>
                      ) : (
                        <span className="text-muted-foreground">—</span>
                      )}
                    </td>
                    <td className="py-2">
                      <ContactName contact={people.person(taskReporter(task))}>
                        {people.name(taskReporter(task)) || task.sender_name || '—'}
                      </ContactName>
                    </td>
                    <td className="py-2">
                      <DropdownMenu>
                        <DropdownMenuTrigger asChild>
                          <button type="button" className="inline-flex items-center gap-1 rounded-md border px-2 py-0.5 text-xs" data-testid={`my-tasks-owner-${task.id}`}>
                            {people.name(taskAssignee(task)) || t`Nobody`}
                            <ChevronDown className="h-3 w-3" />
                          </button>
                        </DropdownMenuTrigger>
                        <DropdownMenuContent align="start" className="max-h-80 overflow-auto">
                          {canOpenContact(people.person(taskAssignee(task))) && (
                            <DropdownMenuItem onSelect={() => setContactCard(people.person(taskAssignee(task)))} data-testid="open-contact">
                              <Trans>Open contact</Trans>
                            </DropdownMenuItem>
                          )}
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
                    <td className="py-2 text-muted-foreground">{ageOf(task.created_date)}</td>
                    <td className="py-2 text-end">
                      <RecapEnd state={state} onRecap={canRecap ? () => recap([row]) : null} testId={`my-tasks-recap-${task.id}`} />
                    </td>
                  </tr>,
                  (task.recap || state.state === 'updating' || state.state === 'failed' || failed[task.id]) && (
                    <tr key={`${task.id}-recap`}>
                      <td />
                      <td colSpan={7} className="pb-3 pt-1">
                        {task.recap ? (
                          <Recap taskId={task.id} saved={task.recap} state={state} error={failed[task.id]} />
                        ) : state.state === 'updating' ? (
                          <div className="text-xs text-muted-foreground">
                            <Trans>Writing the recap…</Trans>
                          </div>
                        ) : (
                          <Failure error={failed[task.id]} state={state} />
                        )}
                      </td>
                    </tr>
                  ),
                ];
              })}
            </tbody>
          </table>
        )}
        {tab === 'open' && ticketList}
      </div>
      {contactCard && <PersonCard person={contactCard} onClose={() => setContactCard(null)} />}
    </div>
  );
  return <>{dialog}{desktop}</>;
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

/** Why a recap was not updated: `error` when it could not start; a run that failed says so, its own words on hover. */
function Failure({ error, state }: { error?: string; state: RecapState }) {
  const run = state.state === 'failed' ? state.error : undefined;
  return (
    <div className="rounded-md border border-destructive/60 bg-destructive/10 px-3 py-2 text-xs" title={error ? undefined : run}>
      {error ?? <Trans>Could not update the recap: the agent did not finish.</Trans>}
    </div>
  );
}

/** The end of a row: the button where a recap is worth making, else why there is none. */
function RecapEnd({ state, onRecap, testId }: { state: RecapState; onRecap: (() => void) | null; testId: string }) {
  if (state.state === 'updating' || state.state === 'current') {
    return (
      <span className="text-xs text-muted-foreground" data-testid={`${testId}-state`}>
        {state.state === 'updating' ? <Trans>Updating…</Trans> : <Trans>Up to date</Trans>}
      </span>
    );
  }
  if (!onRecap || state.state === 'checking') return null;
  return (
    <Button variant="outline" size="sm" className="h-6 px-2 text-xs" onClick={onRecap} data-testid={testId}>
      <Sparkles className="me-1 h-3 w-3" />
      <Trans>Recap</Trans>
    </Button>
  );
}

function Reason({ reason }: { reason: RecapReason }) {
  if (reason.what === 'messages') return <Plural value={reason.count} one="# new message since" other="# new messages since" />;
  if (reason.what === 'status') return <Trans>status changed since</Trans>;
  if (reason.what === 'owner') return <Trans>owner changed since</Trans>;
  return <Trans>title changed since</Trans>;
}

/** A task's kept recap: its age, what moved since, the recap itself, and why updating it failed. */
function Recap({ taskId, saved, state, error }: { taskId: string; saved: TaskSavedRecap; state: RecapState; error?: string }) {
  const ago = formatTimeAgo(saved.at);
  const reason = state.state === 'stale' || state.state === 'failed' ? state.reason : undefined;
  const actionable = state.state === 'current' || state.state === 'checking' || (state.state === 'failed' && !reason);
  // One value per recap: the viewer mounts again when it changes.
  const value = useMemo(() => (actionable ? saved.recap : { ...saved.recap, actions: [] }), [saved.recap, actionable]);
  return (
    <div className="rounded-md border bg-muted/40 px-3 py-2" data-testid={`my-tasks-recapped-${taskId}`}>
      <div className="mb-1 flex items-center gap-1.5 text-xs text-muted-foreground">
        <span>
          <Trans>Recapped {ago}</Trans>
        </span>
        {reason && (
          <>
            <span>·</span>
            <span className="text-amber-600 dark:text-amber-400">
              <Reason reason={reason} />
            </span>
          </>
        )}
      </div>
      <KindValue kind="task.recap" value={value} testId={`my-tasks-recap-value-${taskId}`} />
      {(error || state.state === 'failed') && (
        <div className="mt-2">
          <Failure error={error} state={state} />
        </div>
      )}
    </div>
  );
}
