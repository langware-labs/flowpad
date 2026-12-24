import { t } from '@lingui/core/macro';
import { ContactName } from '@src/components/contacts/ContactName';
import { Trans } from '@lingui/react/macro';
import { SharedTaskView } from '@src/components/task-bar/SharedTaskView';
import { PRIORITY_CONFIG, STATUS_LABELS, statusLabel } from '@src/components/task-bar/constants';
import { isDelegatedTask, openArtifact, STATUS_FAMILIES, statusFamily } from '@src/components/task-bar/task-utils';
import { Input } from '@src/components/ui/input';
import { useEntityByPath } from '@src/hooks/use-entity-by-path';
import { useMobileLayout } from '@src/hooks/use-mobile';
import { MobileTaskDetails } from './MobileTaskDetails';
import { useParentTask } from '@src/hooks/use-parent-task';
import { useTaskConversation } from '@src/hooks/use-task-conversation';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { ActionInfo, dataManager, FSRef, Task, taskAssignee, TaskKind } from '@sdk';
import { useTaskPeople } from '@src/components/task-bar/task-people';
import { cn } from '@src/lib/utils';
import { notify } from '@src/notifications';
import { Archive, ArrowLeft, FileText, User as UserIcon } from 'lucide-react';
import { useCallback, useEffect, useRef, useState } from 'react';
import { AnalyzeStatusButton } from './AnalyzeStatusButton';
import { DelegationBlock } from './DelegationBlock';
import {
  AskedByChip,
  DiscussInConversation,
  HelpTaskContextSection,
  OpenConversationButton,
  RequestFiles,
} from './HelpTaskContext';
import { MemberTasksSection } from './MemberTasksSection';
import { OwnerButton } from './OwnerButton';
import { ParentTaskBlock } from './ParentTaskBlock';
import { TaskAttachments } from './TaskAttachments';
import { TaskDescription } from './TaskDescription';
import { AssetCollisionBadge } from '../AssetCollisionUI';
import { TaskComments } from './TaskComments';

interface TaskAssetEditorProps {
  /** FSRef to the task folder. task.md / spec.md are resolved via child(). */
  fsRef: FSRef;
  /** Pre-resolved task entity (passed by `<EntityResolutionGate>`). */
  task?: Task;
}

const STATUS_OPTIONS: { value: string; label: string }[] = STATUS_FAMILIES.map((value) => ({
  value,
  label: STATUS_LABELS[value],
}));

const PRIORITY_OPTIONS = ['high', 'medium', 'low'] as const;

/** Read-only TaskAttachments never persists — the parent panel in a member
 *  view surfaces the parent's files but can't edit them. */
const NOOP_SAVE = async () => {};

/** Normalize legacy status values (`open`) onto the current enum. */
function normStatus(s?: string): string {
  if (s === 'open') return 'to_do';
  return s || 'to_do';
}

/** `Date | string | null` → `yyyy-mm-dd` for a native date input. */
function toDateInput(v?: Date | string | null): string {
  if (!v) return '';
  const d = typeof v === 'string' ? new Date(v) : v;
  return isNaN(d.getTime()) ? '' : d.toISOString().slice(0, 10);
}

/**
 * Task asset editor — the redesigned task surface. Task is a folder asset:
 * `task.md` holds the fields (owns_main_ref ⇒ the entity is the source of truth,
 * re-rendered on every save). The metadata is edited through a purpose-built
 * header bound to the entity, and the body is the editable Description (free
 * text, stored in `description`) over the Attachments section (the
 * files/folders this task is about, stored in `artifacts`). Received tasks
 * (`shared_by_id`) fall through to the collaboration `SharedTaskView`.
 *
 * Member tasks (`parent_id` set — one member's copy of a group task) render the
 * parent's display fields read-only in a ParentTaskBlock ABOVE a "This task"
 * section carrying only the child's own data (status, assignee, attachments), so
 * nothing is repeated between the two.
 */
export function TaskAssetEditor({ fsRef, task: providedTask }: TaskAssetEditorProps) {
  const { entity: discoveredTask } = useEntityByPath<Task>(
    providedTask ? null : Task.type,
    providedTask ? null : fsRef,
  );
  const task = providedTask ?? discoveredTask;
  const { navigation } = useDockNavigation();
  const taskPeople = useTaskPeople();
  const mobile = useMobileLayout();

  // Keyed on the STABLE typeId so a metadata save() (which hands back a new
  // task ref) doesn't churn child state.
  const taskRef = useRef(task);
  taskRef.current = task;
  const taskKey = task ? task.typeId.toString() : null;
  const parentId = task?.parent_id || null;

  const parent = useParentTask(parentId);
  // The conversation the task lives in (any task); a help task also shows the request it came from.
  const { conversationId, message: helpMessage } = useTaskConversation(task);
  const helpConversationId = task?.kind === TaskKind.VIBE ? conversationId : null;

  const [title, setTitle] = useState(task?.title ?? '');
  useEffect(() => setTitle(task?.title ?? ''), [taskKey]); // eslint-disable-line react-hooks/exhaustive-deps

  // Member task: opportunistically pull fresh parent display fields from the
  // hub (quiet no-op offline). Fire-and-forget — the watched parent query
  // repaints when the merge lands.
  useEffect(() => {
    if (!parentId || !taskRef.current?.id) return;
    void dataManager
      .callAction(new ActionInfo('sync-group', Task.type, taskRef.current.id, 'POST'))
      .catch(() => undefined);
  }, [parentId, taskKey]);

  const save = useCallback(async (patch: Partial<Task>) => {
    // NOT `t`: that shadowed the lingui `t` macro, so the catch below called the
    // Task entity as a tagged template instead of translating the error title.
    const current = taskRef.current;
    if (!current) return;
    const changed = Object.entries(patch).some(
      ([key, value]) => (current as unknown as Record<string, unknown>)[key] !== value,
    );
    if (!changed) return;
    Object.assign(current, patch);
    try {
      await current.save();
      current.markEdit();
    } catch (e) {
      notify.error({
        title: t`Could not save task`,
        message: e instanceof Error ? e.message : 'Save failed.',
      });
    }
  }, []);

  /**
   * "Leave this task" is a DESTINATION, not a history step — the same shape
   * ConversationRoute uses to leave a conversation. It lands in the task list
   * every time, including for a task opened by deep link, where a history step
   * would have had nowhere to go. The navigation bar owns going back.
   */
  const closeTask = useCallback(() => {
    navigation.openDock(DockPointer.forTasks());
  }, [navigation]);

  const commitTitle = useCallback(() => {
    const trimmed = title.trim();
    if (trimmed && trimmed !== taskRef.current?.title) void save({ title: trimmed });
  }, [title, save]);

  /** One code path for every status flip: stamps/clears completed_at, and
   *  gates Done behind the missing-fields dialog (suggest, never block). */
  const applyStatus = useCallback(
    (value: string) => {
      void save({
        status: value,
        completed_at: value === 'done' ? new Date().toISOString() : undefined,
      });
    },
    [save],
  );

  if (!task) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        <Trans>Loading…</Trans>
      </div>
    );
  }

  if (mobile && !task.parent_id && task.kind !== TaskKind.GROUP && !isDelegatedTask(task)) {
    return <MobileTaskDetails key={task.id} task={task} people={taskPeople} />;
  }

  // Received / shared tasks keep the collaboration surface (mapping + conversation).
  if (task.shared_by_id) {
    return <SharedTaskView task={task} conversationId={null} onClose={closeTask} />;
  }

  const status = normStatus(task.status);
  // Member mode: parent mirror resolved. The parent is the single source of
  // truth for title / priority / dates / description — rendered read-only in the
  // ParentTaskBlock above the child's own section. The child owns only its
  // status and its own attachments. Parent missing (deleted / not yet
  // materialized) → plain editor on the child's own fields, never a blank screen.
  const memberMode = !!parentId && !!parent;
  const assignee = taskPeople.label(taskAssignee(task));

  // Status segmented control — always the task's OWN status (a member task owns
  // nothing but this), so it's identical in both modes. A delegated task's status
  // is the ledger's to write (its owner reports it): shown, not set.
  const family = statusFamily(status);
  const statusControl = isDelegatedTask(task) ? (
    <span className="rounded-full border px-3 py-1 text-xs font-medium" data-testid="task-ledger-status">
      {statusLabel(status)}
    </span>
  ) : (
    <div className="inline-flex overflow-hidden rounded-full border">
      {STATUS_OPTIONS.map((opt) => (
        <button
          key={opt.value}
          onClick={() => applyStatus(opt.value)}
          data-testid={`task-editor-status-${opt.value}`}
          className={cn(
            'px-3 py-1 text-xs font-medium transition-colors',
            family === opt.value ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:bg-muted',
          )}
        >
          {opt.label}
        </button>
      ))}
    </div>
  );

  const archiveButton = (
    <button
      onClick={() => void save({ status: 'archived', archived_at: new Date().toISOString() })}
      className="flex items-center gap-1.5 rounded-md px-2 py-1 text-xs text-muted-foreground transition-colors hover:bg-destructive/10 hover:text-destructive"
      title={t`Archive task`}
    >
      <Archive className="h-3.5 w-3.5" />
      <Trans>Archive</Trans>
    </button>
  );

  // ── Member task: parent context on top, this task's own section below ──
  if (memberMode) {
    return (
      <div className="flex h-full flex-col bg-background">
        <div className="flex items-center justify-between border-b px-6 py-3">
          <div className="flex items-center gap-2">
            <button
              onClick={closeTask}
              className="flex items-center gap-1 rounded p-1 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
            >
              <ArrowLeft className="h-3.5 w-3.5" />
              <span className="uppercase tracking-wide">
                <Trans>Member task</Trans>
              </span>
            </button>
            <AssetCollisionBadge />
          </div>
          {archiveButton}
        </div>

        <div className="flex min-h-0 flex-1 flex-col gap-4 overflow-y-auto px-6 py-4">
          {/* Parent's Files & Folders ride INSIDE the parent card's border
              (read-only), shown only when the parent has any, so the member
              sees the group's shared assets grouped under the parent.
              `shrink-0`: the card is `overflow-hidden`, so as a flex child its
              automatic min-height is 0 and the scroll column would otherwise
              compress it to its header — clipping the description + attachments.
              Pin its height and let the column scroll instead. */}
          <div className="shrink-0">
            <ParentTaskBlock
              parent={parent}
              onOpenParent={() => navigation.openDock(DockPointer.forAssetEditorByTypeId('task', parent.typeId))}
            >
              {Array.isArray(parent.artifacts) && parent.artifacts.length > 0 && (
                <TaskAttachments task={parent} save={NOOP_SAVE} readOnly />
              )}
            </ParentTaskBlock>
          </div>

          {/* Parent's comments, read-only — collapsible and collapsed by
              default, always present as an affordance (even with no comments). */}
          <div className="shrink-0">
            <TaskComments task={parent} readOnly collapsible title={t`Parent comments`} />
          </div>

          {/* This task — only the child's OWN data, nothing repeated from above. */}
          <div className="flex flex-col gap-3">
            <div className="flex items-center gap-1.5 text-[10px] font-medium uppercase tracking-wide text-muted-foreground">
              <UserIcon className="h-3.5 w-3.5" />
              <Trans>This task</Trans>
              {assignee ? (
                <span className="normal-case tracking-normal">
                  <Trans>
                    · assigned to <ContactName contact={taskPeople.person(taskAssignee(task))}>{assignee}</ContactName>
                  </Trans>
                </span>
              ) : null}
            </div>
            <div className="flex flex-wrap items-center gap-2">
              {statusControl}
              <AnalyzeStatusButton task={task} />
              {task.analysis_path && (
                <button
                  type="button"
                  onClick={() => openArtifact(task.analysis_path!, navigation)}
                  className="flex items-center gap-1.5 rounded-full border border-transparent px-2.5 py-1 text-xs text-muted-foreground transition-colors hover:bg-muted/60"
                  title={task.analysis_path}
                  data-testid="task-analysis-report"
                >
                  <FileText className="h-3.5 w-3.5" />
                  <Trans>Report</Trans>
                </button>
              )}
            </div>
          </div>

          <div className="shrink-0">
            <TaskAttachments task={task} save={save} />
          </div>

          <TaskComments task={task} />
        </div>
      </div>
    );
  }

  // ── Standard / group task: full editor on the task's own fields ──
  const priority = task.priority;

  return (
    <div className="flex h-full flex-col bg-background">
      {/* ── Header ─────────────────────────────────────────────── */}
      <div className="flex flex-col gap-3 border-b px-6 py-4">
        <div className="flex items-center justify-between">
          <button
            onClick={closeTask}
            className="flex items-center gap-1 rounded p-1 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
          >
            <ArrowLeft className="h-3.5 w-3.5" />
            <span className="uppercase tracking-wide">
              <Trans>Task</Trans>
            </span>
          </button>
          {archiveButton}
        </div>

        <div className="flex items-center gap-3">
          {/* `size` + `w-auto` shrink-wrap the input to its text (the base
              Input is `w-full`) so the Owner pill sits right at the end of
              the title instead of being pushed to the far edge. */}
          <Input
            value={title}
            onChange={(e) => setTitle(e.target.value)}
            onBlur={commitTitle}
            onKeyDown={(e) => {
              if (e.key === 'Enter') (e.target as HTMLInputElement).blur();
            }}
            placeholder={t`Untitled task`}
            data-testid="task-editor-title"
            size={Math.max((title || 'Untitled task').length, 1)}
            className="h-auto w-auto min-w-0 max-w-full border-0 bg-transparent px-0 text-2xl font-semibold shadow-none focus-visible:ring-0"
          />
          <OwnerButton task={task} />
          {helpConversationId && <AskedByChip task={task} />}
          <AssetCollisionBadge />
        </div>

        {/* Meta pill row */}
        <div className="flex flex-wrap items-center gap-2">
          {statusControl}

          <div className="inline-flex items-center gap-1">
            {PRIORITY_OPTIONS.map((p) => (
              <button
                key={p}
                onClick={() => void save({ priority: priority === p ? undefined : p })}
                title={PRIORITY_CONFIG[p]?.label}
                className={cn(
                  'flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs capitalize transition-colors',
                  priority === p
                    ? 'border-foreground/20 bg-muted text-foreground'
                    : 'border-transparent text-muted-foreground hover:bg-muted/60',
                )}
              >
                <span className={cn('h-2 w-2 rounded-full', PRIORITY_CONFIG[p]?.color)} />
                {p}
              </button>
            ))}
          </div>

          <label className="flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs text-muted-foreground">
            <span className="text-[10px] uppercase tracking-wide">
              <Trans>Due</Trans>
            </span>
            <input
              type="date"
              value={toDateInput(task.due_at)}
              onChange={(e) => void save({ due_at: e.target.value ? new Date(e.target.value) : undefined })}
              className="bg-transparent text-xs text-foreground outline-none"
            />
          </label>
          <label className="flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs text-muted-foreground">
            <span className="text-[10px] uppercase tracking-wide">
              <Trans>Start</Trans>
            </span>
            <input
              type="date"
              value={toDateInput(task.start_date)}
              onChange={(e) => void save({ start_date: e.target.value || null })}
              className="bg-transparent text-xs text-foreground outline-none"
            />
          </label>

          <AnalyzeStatusButton task={task} />
          {task.analysis_path && (
            <button
              type="button"
              onClick={() => openArtifact(task.analysis_path!, navigation)}
              className="flex items-center gap-1.5 rounded-full border border-transparent px-2.5 py-1 text-xs text-muted-foreground transition-colors hover:bg-muted/60"
              title={task.analysis_path}
              data-testid="task-analysis-report"
            >
              <FileText className="h-3.5 w-3.5" />
              <Trans>Report</Trans>
            </button>
          )}
        </div>
        {helpConversationId && <OpenConversationButton conversationId={helpConversationId} />}
      </div>

      {/* ── Body ───────────────────────────────────────────────── */}
      {/* Each section takes its natural height and the column scrolls as a whole.
          TaskAttachments' internal `flex-1` is neutralized by the plain block
          wrapper so it can't grow and overlap the comments below it. */}
      <div className="flex min-h-0 flex-1 flex-col overflow-y-auto">
        <DelegationBlock task={task} />
        <div className="shrink-0">
          {helpConversationId ? (
            <HelpTaskContextSection
              conversationId={helpConversationId}
              fallback={<TaskDescription task={task} save={save} />}
            />
          ) : (
            <TaskDescription task={task} save={save} />
          )}
        </div>
        <MemberTasksSection task={task} />
        {helpConversationId && (
          <div className="shrink-0">
            <RequestFiles message={helpMessage} conversationId={helpConversationId} />
          </div>
        )}
        <div className="shrink-0">
          <TaskAttachments task={task} save={save} />
        </div>
        {/* A task that lives in a conversation is discussed there: no second place to write. */}
        <div className="shrink-0 px-6 py-4">
          {conversationId ? <DiscussInConversation conversationId={conversationId} /> : <TaskComments task={task} />}
        </div>
      </div>
    </div>
  );
}
