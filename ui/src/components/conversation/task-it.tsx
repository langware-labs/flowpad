import { t } from '@lingui/core/macro';
import { OpenContactButton } from '@src/components/contacts/ContactName';
import { type ReactNode, useMemo, useRef, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { ChevronDown, Cloud, HardDrive, UserPlus } from 'lucide-react';
import {
  dataManager,
  hubAction,
  fsManager,
  Project,
  QueryRequest,
  Task,
  TypeId,
  isSelfAssigned,
  isTaskAssignee,
  isTaskReporter,
  normalizeEmail,
  samePerson,
  taskAssignee,
  taskReporter,
  type ConversationParticipant,
  type TaskableMessage,
  type TaskViewer,
} from '@sdk';
import { sendReply } from '@sdk/entities/notifications';
import { grantableRoleSet, Role, roleCapabilities } from '@sdk/models/roles';
import { isValidEntityId } from '@sdk/models/TypeId';
import { useMembershipAvailability } from '@src/hooks/use-membership-availability';
import { STATUS_FAMILY_CHIP, statusLabel } from '@src/components/task-bar/constants';
import { useTaskPeople } from '@src/components/task-bar/task-people';
import {
  isDelegatedTask,
  PICKABLE_STATUSES,
  statusFamily,
  taskOwner,
  TaskStatus,
} from '@src/components/task-bar/task-utils';
import { ContactPicker } from '@src/components/contact-picker/ContactPicker';
import { Button } from '@src/components/ui/button';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@src/components/ui/dropdown-menu';
import { Input } from '@src/components/ui/input';
import { Popover, PopoverAnchor, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { useCloudLoginGate } from '@src/hooks/use-cloud-login-gate';
import { useTaskViewer } from '@src/hooks/use-my-email';
import { errorMessage } from '@src/lib/error-message';
import { guardCloudAction } from '@src/services/privacy-guard';
import { CHIP_LAYOUT, chipStyleFor } from './EntityChip';
import { StatusSwitchBar } from './StatusSwitchBar';
import { useEntitiesQuery } from '@sdk/react/hooks';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { DockPointer } from '@src/navigation/DockPointer';
import { LOCAL_COMPUTE_NODE } from '@src/navigation/asset-doc-types';
import { registerCommand } from '@src/notifications/commands';
import { notify } from '@src/notifications/notify';

/**
 * "Task it" — one click turns a conversation message into a task: a plain {@link Task} assigned to
 * me, linked to the message and its conversation. The same call serves
 * the bubble's hover action and the composer's "send as task" toggle.
 */

const UNDO_COMMAND = 'task-it.undo';
const NO_TASKS: Task[] = [];
/** Messages whose task is being created right now. The server answers a repeat create with the
 *  first task, but only once that task is saved; a double click lands inside the save. */
const inFlight = new Set<string>();

/** The control's tooltip, shared by the bubble and the composer. */
export const taskItHint = () => t`Task it — make this message a task`;

/** The Task type's own glyph (`TaskInfo.icon`), resolved only where the control renders. */
export function TaskItIcon({ className }: { className?: string }) {
  const Glyph = iconForType(Task.type);
  return <Glyph className={className} />;
}

/** The request a conversation-less caller holds (its query never runs). */
const NO_CONVERSATION = new QueryRequest({ type: Task.type, name: 'task-it:no-conversation' });

/**
 * Every task of this conversation: the ones with a context edge to it — made from its messages
 * ("Task it"), asked in it (a help request), or created with it. One query, shared by every reader,
 * the same on both machines because the link travels with the task.
 */
export function useConversationTasks(conversationId: string | null | undefined): Task[] {
  const request = useMemo(
    () => (conversationId ? Task.ofConversation(conversationId) : NO_CONVERSATION),
    [conversationId],
  );
  const { data: tasks = NO_TASKS } = useEntitiesQuery<Task>(request, { enabled: !!conversationId });
  return tasks;
}

/** The tasks made from this conversation's messages, keyed by message id. */
export function useMessageTasks(conversationId: string | null | undefined): Map<string, Task> {
  const tasks = useConversationTasks(conversationId);
  return useMemo(() => {
    const byMessage = new Map<string, Task>();
    for (const task of tasks) if (task.messageId) byMessage.set(task.messageId, task);
    return byMessage;
  }, [tasks]);
}

/** A task's status as a chip — its bucket's colors (New / In progress / Done). A button when it acts. */
export function TaskStatusChip({ status, onClick }: { status?: string; onClick?: () => void }) {
  const className = `${CHIP_LAYOUT} ${STATUS_FAMILY_CHIP[statusFamily(status)]}`;
  const label = statusLabel(status);
  return onClick ? (
    <button type="button" onClick={onClick} className={className} title={t`Status`} data-testid="task-status-chip">
      {label}
    </button>
  ) : (
    <span className={className} data-testid="task-status-chip">
      {label}
    </span>
  );
}

/** Who a task's owner is, as the chip says it: the group, else "Me" for my own, else the assignee's name. */
function useOwnerLabel(task: Task, me?: TaskViewer): string | null {
  const people = useTaskPeople();
  const owner = taskOwner(task);
  const assignee = taskAssignee(task);
  if (!owner || !assignee || owner !== (task.assignee || task.assignee_id)) return owner;
  return isTaskAssignee(task, me ?? people.me) ? t`Me` : people.label(assignee);
}

/** Where a task lives, said once: on this machine only, or shared through the cloud. */
function locationTip(task: Task, owner: string | null): string {
  return task.remote ? t`Shared via cloud with ${owner ?? ''}` : t`This task is local on this machine`;
}

/** The chip's face: where the task lives (local / cloud) and who owns it. */
function OwnerFace({ task, me }: { task: Task; me?: TaskViewer }) {
  const label = useOwnerLabel(task, me);
  const Glyph = task.remote ? Cloud : HardDrive;
  return (
    <>
      <Glyph
        className={`h-3 w-3 shrink-0 ${task.remote ? 'text-cloud' : 'text-muted-foreground'}`}
        data-task-location={task.remote ? 'cloud' : 'local'}
        aria-hidden="true"
      />
      <span className="max-w-[14rem] truncate">{label}</span>
    </>
  );
}

/** A task's owner as a chip — where it lives (local / cloud) and who owns it; nothing when it has none. */
export function TaskOwnerChip({ task, me, onClick }: { task: Task; me?: TaskViewer; onClick?: () => void }) {
  const owner = taskOwner(task);
  if (!owner) return null;
  const className = `${CHIP_LAYOUT} ${chipStyleFor()}`;
  const tip = locationTip(task, owner);
  return onClick ? (
    <button type="button" onClick={onClick} className={className} title={tip} data-testid="task-owner-chip">
      <OwnerFace task={task} me={me} />
    </button>
  ) : (
    <span className={className} title={tip} data-testid="task-owner-chip">
      <OwnerFace task={task} me={me} />
    </span>
  );
}

/** Who a task can be handed to from a conversation: its members, then the address book / an email. */
export interface TaskPeople {
  sourceBacked?: boolean;
  members?: ConversationParticipant[];
  /** My address — never offered to myself as "someone else", and how "Me" is recognized. */
  me?: string | null;
  /** My cloud user id — the roster names me by it. */
  cloudUserId?: string | null;
}

/** Task permissions belong to the task, even when the surrounding channel has no roster. */
export function taskAccess(task: Task, me: TaskViewer, roles: string[], available: boolean) {
  const grants = grantableRoleSet(roles);
  const canAssign = available && (!task.remote || grants.includes(Role.EDITOR));
  const canAdd = available && (!task.remote || (grants.includes(Role.READER) && grants.includes(Role.RUNNER)));
  const canEdit = !task.remote || (available && roleCapabilities(roles).has(Role.EDITOR));
  const handBack = canEdit && isTaskAssignee(task, me) && !!taskReporter(task) && !isTaskReporter(task, me);
  return { canAssign, canAdd, canEdit, handBack };
}

export function useTaskAccess(task: Task, people?: TaskPeople) {
  const { available, reason } = useMembershipAvailability();
  const { data, isLoading, isError } = useQuery({
    queryKey: ['task-permissions', task.id, task.assignee_id, task.assignee, people?.cloudUserId, people?.me],
    enabled: !!task.remote && available,
    queryFn: async () => {
      const action = hubAction('', Task.type, task.id, 'GET');
      action.queryParameters = { expand: 'permissions' };
      const row = await dataManager.callAction<undefined, { expand?: { roles?: string[] } }>(action);
      return row?.expand?.roles ?? [];
    },
    retry: false,
  });
  const roles = isError ? [] : (data ?? []);
  const access = taskAccess(task, { user_id: people?.cloudUserId, email: people?.me }, roles, available);
  let restriction = null;
  if (!available) {
    restriction = reason === 'local' ? t`Sharing is unavailable in Local mode.` : t`Sign in to share this task.`;
  } else if (isLoading) {
    restriction = t`Checking permissions…`;
  } else if (!access.canAssign) {
    restriction = roles.length
      ? t`Only the task owner or an admin can add people or assign someone new.`
      : t`Could not confirm task permissions.`;
  }
  return { ...access, restriction };
}

/** An address as compared everywhere (`normalizeEmail`), `''` for none. */
function fold(value: string | null | undefined): string {
  return normalizeEmail(value ?? '') ?? '';
}

function emailOf(p: ConversationParticipant): string {
  return fold(p.email);
}

/** One key per person a task can go to: their hub user id, else their email. `''` for a row that names
 *  nobody the hub knows — a channel's participant carries the channel's own handle as `user_id`. */
function personKey(p: ConversationParticipant | null | undefined): string {
  const id = p?.user_id?.trim() ?? '';
  return (isValidEntityId(id) && id) || (p ? emailOf(p) : '');
}

/** Set a task's status — the one write every status surface makes. A shared task's save reflects to the
 *  hub (the store adds `Hub-Reflect` for a remote entity), so the other person has it too; the backend
 *  records the change as the task's history, which both threads read. */
export async function saveTaskStatus(task: Task, status: string): Promise<void> {
  if (task.status === status) return;
  const previous = { status: task.status, completed_at: task.completed_at };
  task.status = status;
  task.completed_at = status === TaskStatus.DONE ? new Date().toISOString() : null;
  try {
    await task.save();
  } catch (e) {
    if (task.status === status) Object.assign(task, previous);
    throw e;
  }
  task.markEdit();
}

export async function setTaskStatus(task: Task, status: string): Promise<void> {
  try {
    await saveTaskStatus(task, status);
  } catch (e) {
    notify.error({ title: t`Could not save task`, message: e instanceof Error ? e.message : String(e) });
  }
}

/** Closing a task someone else asked for, in its conversation, takes a line they will read there. */
export function needsDoneMessage(task: Task, me: TaskViewer): boolean {
  return !!task.conversationId && !!taskReporter(task) && !isTaskReporter(task, me);
}

/** What closing a task usually says. */
const doneLines = () => [
  t`Fixed — please check that it works now.`,
  t`Done as asked.`,
  t`Answered in this conversation.`,
  t`Works as designed — nothing to fix.`,
  t`Could not reproduce it.`,
];

/** The prompt's lines: a usual one in one click, or one's own. Mounted only while the prompt is open. */
export function TaskDoneLines({ task, onClosed }: { task: Task; onClosed: () => void }) {
  const { name } = useTaskPeople();
  const [text, setText] = useState('');
  const [busy, setBusy] = useState(false);
  const asker = name(taskReporter(task));
  const [sent, setSent] = useState(false);
  const [error, setError] = useState('');
  const close = async (line?: string) => {
    const conversationId = task.conversationId;
    if (busy || !conversationId || (!sent && !line)) return;
    setBusy(true);
    setError('');
    try {
      // If only the status save failed, the reply is already in the conversation.
      if (!sent && line) {
        await sendReply({ conversationId }, line);
        setSent(true);
      }
      await saveTaskStatus(task, TaskStatus.DONE);
      onClosed();
    } catch (e) {
      setError(errorMessage(e, t`Could not close task`));
    } finally {
      setBusy(false);
    }
  };
  if (sent && error) return (
    <>
      <p className="text-sm">{t`Reply sent`}</p>
      <p role="alert" className="text-sm text-destructive">{error}</p>
      <Button disabled={busy} onClick={() => void close()}>{t`Mark done`}</Button>
    </>
  );
  return (
    <>
      <div className="px-2 pb-1 text-xs text-muted-foreground">{t`Done — tell ${asker} how it ended`}</div>
      {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
      {doneLines().map((line) => (
        <button
          key={line}
          type="button"
          disabled={busy}
          onClick={() => void close(line)}
          className="block w-full rounded px-2 py-1.5 text-start text-sm hover:bg-accent disabled:opacity-50"
          data-testid="task-done-line"
        >
          {line}
        </button>
      ))}
      <form
        className="mt-1 flex items-center gap-1.5 border-t pt-2"
        onSubmit={(e) => {
          e.preventDefault();
          void close(text.trim());
        }}
      >
        <Input
          value={text}
          onChange={(e) => setText(e.target.value)}
          placeholder={t`Or write your own`}
          className="h-8 min-w-0 flex-1"
          data-testid="task-done-text"
        />
        <Button type="submit" size="sm" disabled={busy || !text.trim()} data-testid="task-done-send">
          {t`Send`}
        </Button>
      </form>
    </>
  );
}

/** What a person picks on a task: New | In progress | Done, and Waiting for reply when someone else asked
 *  for it — it then waits for them. Nothing sets Waiting but this pick (or an agent's named outcome). */
type PickedStatus = Exclude<(typeof PICKABLE_STATUSES)[number], typeof TaskStatus.CANCELED>;

export function pickableStatuses(task: Task): PickedStatus[] {
  const someoneElseAsked = !!taskReporter(task) && !isSelfAssigned(task);
  return PICKABLE_STATUSES.filter(
    (s): s is PickedStatus => s !== TaskStatus.CANCELED && (s !== TaskStatus.WAITING_REPLY || someoneElseAsked),
  );
}

const pickedStatus = (task: Task): PickedStatus =>
  task.status === TaskStatus.WAITING_REPLY ? TaskStatus.WAITING_REPLY : statusFamily(task.status);

/** A status pick, for both status controls: Done on a task someone else asked for opens the closing prompt
 *  ({@link TaskDonePrompt}) instead of closing it; any other pick is set at once. */
function useStatusPick(task: Task) {
  const me = useTaskViewer();
  const [closing, setClosing] = useState(false);
  const asksLine = (status: PickedStatus) => status === TaskStatus.DONE && needsDoneMessage(task, me);
  return { closing, setClosing, asksLine };
}

/** The closing line of a task, asked for under the status control (`children`) it was picked on. */
function TaskDonePrompt({
  task,
  open,
  onOpenChange,
  children,
}: {
  task: Task;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  children: ReactNode;
}) {
  return (
    <Popover open={open} onOpenChange={onOpenChange}>
      <PopoverAnchor asChild>{children}</PopoverAnchor>
      <PopoverContent className="w-80 p-2" align="start" data-testid="task-done-prompt">
        <TaskDoneLines task={task} onClosed={() => onOpenChange(false)} />
      </PopoverContent>
    </Popover>
  );
}

/** A task's status as a menu: New / In progress / Done. Read-only for a delegated task (its ledger moves it). */
export function TaskStatusMenu({ task, readOnly }: { task: Task; readOnly?: boolean }) {
  const { closing, setClosing, asksLine } = useStatusPick(task);
  // The prompt opens only after the menu has closed (`onCloseAutoFocus`), as in `TopBarMoreMenu`: opened
  // while the menu is still closing, the menu's own dismissal would close it at once.
  const prompting = useRef(false);
  if (readOnly || isDelegatedTask(task)) return <TaskStatusChip status={task.status} />;
  const current = pickedStatus(task);
  return (
    <DropdownMenu>
      <TaskDonePrompt task={task} open={closing} onOpenChange={setClosing}>
        <DropdownMenuTrigger asChild>
          <button
            type="button"
            className={`${CHIP_LAYOUT} ${STATUS_FAMILY_CHIP[statusFamily(current)]}`}
            title={t`Change status`}
            data-testid="task-status-chip"
          >
            {statusLabel(task.status)}
          </button>
        </DropdownMenuTrigger>
      </TaskDonePrompt>
      <DropdownMenuContent
        align="start"
        data-testid="task-status-menu"
        onCloseAutoFocus={(e) => {
          if (!prompting.current) return;
          prompting.current = false;
          e.preventDefault();
          requestAnimationFrame(() => setClosing(true));
        }}
      >
        {pickableStatuses(task).map((status) => (
          <DropdownMenuItem
            key={status}
            disabled={status === current}
            onSelect={() => {
              if (asksLine(status)) prompting.current = true;
              else void setTaskStatus(task, status);
            }}
            data-testid={`task-status-${status}`}
          >
            {statusLabel(status)}
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/** A task's status in the open — New | In progress | (Waiting for reply) | Done, the current one lit — set in one click.
 *  Read-only (the chip) for a delegated task and for someone who cannot edit it. */
export function TaskStatusSwitch({ task, readOnly }: { task: Task; readOnly?: boolean }) {
  const { closing, setClosing, asksLine } = useStatusPick(task);
  if (readOnly || isDelegatedTask(task)) return <TaskStatusChip status={task.status} />;
  const current = pickedStatus(task);
  const lit =
    current === TaskStatus.TO_DO
      ? 'border border-border bg-background text-foreground shadow-sm'
      : STATUS_FAMILY_CHIP[statusFamily(current)];
  const pick = (status: PickedStatus) => {
    if (status === current) return;
    if (asksLine(status)) setClosing(true);
    else void setTaskStatus(task, status);
  };
  return (
    <TaskDonePrompt task={task} open={closing} onOpenChange={setClosing}>
      <StatusSwitchBar
        options={pickableStatuses(task).map((status) => ({ value: status, label: statusLabel(status) }))}
        value={current}
        litClassName={lit}
        onPick={pick}
        ariaLabel={t`Task status`}
        testId="task-status-switch"
      />
    </TaskDonePrompt>
  );
}

/** A task's owner as a menu: where it lives and who owns it, and — on click — hand it to someone: the
 *  conversation's members first, then the address book or an email. Handing it to someone else shares it
 *  through the cloud (`Task.assign`); in Local privacy mode only "Me" is offered. */
export function TaskOwnerMenu({
  task,
  people,
  access,
  label,
  onAssigned,
  notifyOnAssign = false,
}: {
  task: Task;
  people?: TaskPeople;
  access?: ReturnType<typeof useTaskAccess>;
  label?: string;
  onAssigned?: () => void;
  notifyOnAssign?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [picked, setPicked] = useState<ConversationParticipant[]>([]);
  const [sending, setSending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const ensureCloudLogin = useCloudLoginGate();
  const taskPeople = useTaskPeople();
  const me = fold(people?.me);
  const cloudUserId = people?.cloudUserId ?? null;
  const viewer = useMemo(() => ({ user_id: cloudUserId, email: me || null }), [cloudUserId, me]);
  const mine = isTaskAssignee(task, viewer);
  const { assignee_id: assigneeId, assignee: assigneeEmail } = task;
  // A member is known by their hub user id, their email, or both: the roster often carries no email.
  const others = useMemo(() => {
    const seen = new Set<string>();
    const assignee = { user_id: assigneeId, email: assigneeEmail };
    return (people?.members ?? []).filter((p) => {
      const key = personKey(p);
      if (!key || samePerson(p, viewer) || samePerson(p, assignee) || seen.has(key)) return false;
      seen.add(key);
      return true;
    });
  }, [people?.members, viewer, assigneeId, assigneeEmail]);

  if (isDelegatedTask(task)) return <TaskOwnerChip task={task} me={viewer} />;

  const reporter = taskReporter(task);
  const assign = async (person: ConversationParticipant) => {
    if (access && !access.canAssign && !(access.handBack && samePerson(person, reporter))) return;
    const toMe = samePerson(person, viewer);
    if (!toMe && !guardCloudAction('share')) return;
    setSending(true);
    setError(null);
    try {
      // In a conversation the people are already here: no second conversation to tell them.
      await task.assign(person, { notify: notifyOnAssign, ensureCloudLogin });
      task.markEdit();
      onAssigned?.();
      setOpen(false);
      setPicked([]);
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setSending(false);
    }
  };

  const owner = taskOwner(task);
  return (
    <Popover
      open={open}
      onOpenChange={(o) => {
        setOpen(o);
        if (!o) {
          setPicked([]);
          setError(null);
        }
      }}
    >
      <PopoverTrigger asChild>
        <button
          type="button"
          className={`${CHIP_LAYOUT} ${chipStyleFor()}`}
          title={label ? owner || t`Assign` : locationTip(task, owner)}
          data-testid="task-owner-chip"
        >
          {label ? (
            <>
              {label}
              <ChevronDown className="size-3" aria-hidden />
            </>
          ) : owner ? (
            <OwnerFace task={task} me={viewer} />
          ) : (
            <>
              <UserPlus className="h-3 w-3 shrink-0" aria-hidden="true" />
              <span>{t`Assign`}</span>
            </>
          )}
        </button>
      </PopoverTrigger>
      <PopoverContent className="w-80 p-3" align="start" data-testid="task-owner-menu">
        <div className="flex flex-col gap-2">
          <OpenContactButton person={taskPeople.person(taskAssignee(task))} />
          <div className="text-[10px] font-medium uppercase tracking-wide text-muted-foreground">{t`Assign to`}</div>
          {error && (
            <span role="alert" className="text-xs text-destructive">
              {error}
            </span>
          )}
          {access?.restriction ? (
            <>
              <span className="text-xs text-muted-foreground">{access.restriction}</span>
              {access.handBack && reporter && (
                <Button size="sm" disabled={sending} onClick={() => void assign({ ...reporter })}>
                  {t`Return to ${taskPeople.name(reporter)}`}
                </Button>
              )}
            </>
          ) : (
            <>
              {(me || cloudUserId) && !mine && (
                <button
                  type="button"
                  disabled={sending}
                  onClick={() => void assign({ ...viewer, name: null })}
                  className="rounded-md px-2 py-1.5 text-start text-sm hover:bg-muted"
                  data-testid="task-owner-me"
                >
                  {t`Me`}
                </button>
              )}
              {others.length > 0 && (
                <div className="flex flex-col" data-testid="task-owner-members">
                  <div className="px-2 pb-0.5 text-[11px] text-muted-foreground">{t`In this conversation`}</div>
                  {others.map((p) => (
                    <button
                      key={personKey(p)}
                      type="button"
                      disabled={sending}
                      onClick={() => void assign(p)}
                      className="flex items-center justify-between gap-2 rounded-md px-2 py-1.5 text-start text-sm hover:bg-muted"
                      data-testid="task-owner-member"
                      data-email={emailOf(p)}
                    >
                      <span className="truncate">{p.name || p.email || taskPeople.name(p)}</span>
                      {p.name && <span className="truncate text-xs text-muted-foreground">{p.email}</span>}
                    </button>
                  ))}
                </div>
              )}
              <ContactPicker
                value={picked}
                onChange={setPicked}
                max={1}
                includeGroups={false}
                placeholder={t`Search a contact or type an email`}
                testId="task-owner-search"
              />
              <div className="flex items-center justify-between gap-2">
                <span className="text-[11px] text-muted-foreground">
                  {task.remote ? t`Shared via cloud` : t`Assigning someone else shares it through the cloud`}
                </span>
                <Button
                  size="sm"
                  disabled={!personKey(picked[0]) || samePerson(picked[0], taskAssignee(task)) || sending}
                  onClick={() => picked[0] && void assign(picked[0])}
                  data-testid="task-owner-assign"
                >
                  {sending ? t`Assigning…` : t`Assign`}
                </Button>
              </div>
            </>
          )}
        </div>
      </PopoverContent>
    </Popover>
  );
}

interface TaskMenusProps {
  task: Task;
  people?: TaskPeople;
  /** Draws the status; the menu chip when absent. */
  status?: (readOnly: boolean) => ReactNode;
}

function MenusRow({ task, people, status, access }: TaskMenusProps & { access?: ReturnType<typeof useTaskAccess> }) {
  const readOnly = !!access && !access.canEdit;
  return (
    <>
      {status ? status(readOnly) : <TaskStatusMenu task={task} readOnly={readOnly} />}
      <TaskOwnerMenu task={task} people={people} access={access} />
    </>
  );
}

function SharedTaskMenus(props: TaskMenusProps) {
  return <MenusRow {...props} access={useTaskAccess(props.task, props.people)} />;
}

/** A task's status and owner, both of which act — as far as this person may. */
export function TaskMenus(props: TaskMenusProps) {
  const shared = props.people?.sourceBacked && props.task.remote && !isDelegatedTask(props.task);
  return shared ? <SharedTaskMenus {...props} /> : <MenusRow {...props} />;
}

/** The task as a chip that opens it. */
export function TaskOpenChip({ label, onOpen, testId }: { label: string; onOpen: () => void; testId: string }) {
  return (
    <button
      type="button"
      onClick={onOpen}
      className={`${CHIP_LAYOUT} ${chipStyleFor(Task.type)}`}
      title={t`Open task`}
      aria-label={t`Open task`}
      data-testid={testId}
    >
      <TaskItIcon className="h-3 w-3 shrink-0" />
      <span className="max-w-[24rem] truncate">{label}</span>
    </button>
  );
}

/** The task under a message — its title (opens it), its status and its owner, both of which act. The same
 *  chips under a "Task it" message and on a task thread's first message. */
export function TaskChips({ task, onOpen, people }: { task: Task; onOpen: () => void; people?: TaskPeople }) {
  return (
    <div className="mt-1.5 flex flex-wrap items-center gap-1.5" data-testid="message-task-chips">
      <TaskOpenChip label={task.title || t`Task`} onOpen={onOpen} testId="message-task-it" />
      <TaskMenus task={task} people={people} />
    </div>
  );
}

/** Create the task for a message, then offer Open / Undo. */
export async function taskIt(
  message: TaskableMessage,
  opts: { me?: string | null; meId?: string | null; projectId?: string | null },
): Promise<void> {
  const key = message.id ?? '';
  if (key && inFlight.has(key)) return;
  if (key) inFlight.add(key);
  try {
    const project = opts.projectId ? { typeId: new TypeId(Project.type, opts.projectId) } : null;
    const task = await Task.fromMessage(message, { me: opts.me, meId: opts.meId, project });
    const typeId = task.typeId.toString();
    registerUndoCommand();
    notify.success({
      id: `task-it-${message.id ?? typeId}`,
      title: t`Tasked: ${task.title}`,
      typeId,
      actions: [
        { label: t`Open`, href: DockPointer.forAssetEditorByTypeId(Task.type, task.typeId).toUrl() },
        { label: t`Undo`, command: UNDO_COMMAND, args: { typeId } },
      ],
    });
  } catch (err) {
    console.error('[task-it] create failed', err);
    notify.error({ title: t`Could not create the task` });
  } finally {
    inFlight.delete(key);
  }
}

/**
 * Undo = the task never happened: its row AND its folder. Deleting the row alone leaves `task.md`
 * on disk (the graph delete removes only the row — a workaround until it removes the carrier), and
 * the left folder would keep the name taken and come back on the next index scan.
 */
async function undoTaskIt(typeId: string): Promise<void> {
  const task = await dataManager.getByTypeId<Task>(new TypeId(typeId));
  if (!task) return;
  if (task.remote) {
    // Already handed to someone: it is on their machine too — taking it back is the owner's call, not an undo.
    notify.warning({ title: t`This task is already shared`, message: t`Reassign it to yourself instead.` });
    return;
  }
  const folder = task.asset_ref;
  await task.delete();
  if (folder) await fsManager.delete(LOCAL_COMPUTE_NODE, folder.replace(/^\/+/, ''));
}

/**
 * Registered when a toast first offers Undo, not on import: this module is imported by the message
 * bubble, which sits on an import cycle with the command registry, and a top-level registration ran
 * before the registry existed ("Cannot access 'registry' before initialization").
 */
function registerUndoCommand(): void {
  registerCommand(UNDO_COMMAND, (args, ctx) => {
    if (!args.typeId) return;
    notify.dismiss(ctx.id);
    void undoTaskIt(String(args.typeId)).catch((err) => {
      console.error('[task-it] undo failed', err);
      notify.error({ title: t`Could not remove the task` });
    });
  });
}
