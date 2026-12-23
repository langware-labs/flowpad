import { useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { Check, ChevronRight, CircleCheck, MessageSquare, Undo2 } from 'lucide-react';
import { PageId, samePerson, type Task, taskAssignee, taskReporter, type TaskPerson } from '@sdk';
import {
  needsDoneMessage, pickableStatuses, saveTaskStatus, TaskDoneLines, TaskOwnerMenu, TaskStatusChip, useTaskAccess,
} from '@src/components/conversation/task-it';
import { isTaskArchived, statusLabel } from '@src/components/task-bar/constants';
import type { useTaskPeople } from '@src/components/task-bar/task-people';
import { TaskStatus } from '@src/components/task-bar/task-utils';
import { Button } from '@src/components/ui/button';
import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@src/components/ui/dialog';
import { useCloudLoginGate } from '@src/hooks/use-cloud-login-gate';
import { guardCloudAction } from '@src/services/privacy-guard';
import { errorMessage } from '@src/lib/error-message';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { ViewType } from '@src/types/ViewType';
import { TaskAttachments } from './TaskAttachments';

interface Props {
  task: Task;
  people: ReturnType<typeof useTaskPeople>;
}

type Change = { owner: TaskPerson } | { status: string };

export function MobileTaskDetails({ task, people }: Props) {
  const { t } = useLingui();
  const { navigation, currentDock } = useDockNavigation();
  const ensureCloudLogin = useCloudLoginGate();
  const viewer = { me: people.me?.email, cloudUserId: people.me?.user_id };
  const access = useTaskAccess(task, viewer);
  const [sheet, setSheet] = useState<'status' | 'reply'>();
  const [undo, setUndo] = useState<Change>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const owner = taskAssignee(task);
  const done = task.status === TaskStatus.DONE;
  const created = currentDock?.options?.created === '1' && (!task.status || task.status === TaskStatus.TO_DO) && !undo;
  const description = task.descriptionPlainText.trim();
  const canEdit = access.canEdit && !isTaskArchived(task);
  const previous = task.status || TaskStatus.TO_DO;
  const assigned = undo && 'owner' in undo;
  const change = async (update: Change, reverting = false) => {
    if (busy) return;
    if ('status' in update && update.status === TaskStatus.DONE && needsDoneMessage(task, people.me)) {
      setSheet('reply');
      return;
    }
    setSheet(undefined);
    setError('');
    setBusy(true);
    try {
      if ('status' in update) {
        await saveTaskStatus(task, update.status);
        setUndo(reverting ? undefined : { status: previous });
      } else {
        if (!samePerson(update.owner, people.me) && !guardCloudAction('share')) return;
        await task.assign({ ...update.owner }, { notify: !task.conversationId, ensureCloudLogin });
        task.markEdit();
        setUndo(undefined);
      }
    } catch (err) {
      setError(errorMessage(err, t`Could not save task`));
    } finally {
      setBusy(false);
    }
  };
  const conversationId = task.conversationId;
  return (
    <section className="mobile-page" data-testid="mobile-task-details">
      <div className="mobile-list">
        <p className="mobile-subtitle pt-5 font-semibold">
          {done ? t`Task completed` : assigned ? t`Task reassigned` : created ? t`Task created` : task.project_name || t`Task details`}
        </p>
        <h1 className="mobile-title my-2 break-words" dir="auto">{task.title || t`Untitled task`}</h1>
        {description && <p className="mb-5 whitespace-pre-wrap break-words text-muted-foreground" dir="auto">{description}</p>}
        <fieldset className="min-w-0 rounded-2xl border px-4 text-sm" disabled={busy || isTaskArchived(task)}>
          <div className="mobile-row justify-between [&_button]:min-h-11 [&_button]:max-w-[65%] [&_button]:truncate">
            <Trans>Owner</Trans>
            <TaskOwnerMenu
              task={task}
              people={viewer}
              access={access}
              label={people.name(owner) || t`Nobody`}
              notifyOnAssign={!conversationId}
              onAssigned={() => setUndo(owner ? { owner } : undefined)}
            />
          </div>
          <button
            className="mobile-row w-full text-start"
            aria-label={t`Update status`}
            onClick={() => setSheet('status')}
            disabled={!canEdit}
            data-testid="mobile-task-status"
          >
            <span className="flex-1"><Trans>Status</Trans></span>
            <TaskStatusChip status={task.status} />
            {canEdit && <ChevronRight className="size-4 rtl:-scale-x-100" />}
          </button>
          <div className="flex min-h-14 items-center justify-between gap-3">
            <span className="shrink-0"><Trans>Opened by</Trans></span>
            <span className="truncate">{people.name(taskReporter(task)) || task.sender_name || '—'}</span>
          </div>
        </fieldset>
        {conversationId && (
          <button className="mobile-row w-full text-start" onClick={() => navigation.openDock(DockPointer.forConversation(conversationId))}>
            <MessageSquare className="size-5" />
            <Trans>Source conversation</Trans>
          </button>
        )}
        {!!task.artifacts?.length && <TaskAttachments task={task} readOnly save={async () => {}} />}
        {(done || created) && (
          <button className="mobile-row w-full" onClick={() => navigation.openPage(PageId.DESK, ViewType.MY_TASKS, done ? 'done' : 'all')}>
            <CircleCheck className="size-5" />
            {done ? t`View completed tasks` : t`All tasks`}
          </button>
        )}
        {undo && !done && (assigned ? access.canAssign : canEdit) && (
          <Button variant="ghost" className="mt-3 h-11 w-full" disabled={busy} onClick={() => void change(undo, true)}>
            <Undo2 /><Trans>Undo change</Trans>
          </Button>
        )}
        {error && <p role="alert" className="mt-4 text-destructive">{error}</p>}
      </div>
      {canEdit && (
        <Button
          variant={done ? 'outline' : 'default'}
          className="m-4 h-11 shrink-0 rounded-xl"
          data-testid="mobile-task-complete"
          disabled={busy}
          onClick={() => done
            ? void change({ status: undo && 'status' in undo ? undo.status : TaskStatus.TO_DO }, true)
            : void change({ status: TaskStatus.DONE })}
        >
          {done ? <><Undo2 /><Trans>Undo completion</Trans></> : <><Check /><Trans>Mark done</Trans></>}
        </Button>
      )}
      <Dialog open={!!sheet} onOpenChange={(next) => !next && setSheet(undefined)}>
        <DialogContent className="[&_button]:min-h-11">
          <DialogHeader><DialogTitle>{sheet === 'reply' ? t`Mark done` : t`Update status`}</DialogTitle></DialogHeader>
          {sheet === 'reply' ? (
            <TaskDoneLines task={task} onClosed={() => { setUndo({ status: previous }); setSheet(undefined); }} />
          ) : (
            pickableStatuses(task).map((status) => (
              <button key={status} className="flex items-center justify-between border-b" disabled={status === previous}
                onClick={() => void change({ status })} data-testid={`task-status-${status}`}>
                {statusLabel(status)}
                {status === previous && <Check className="size-5" />}
              </button>
            ))
          )}
        </DialogContent>
      </Dialog>
    </section>
  );
}
