import { useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import type { Task } from '@sdk';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@src/components/ui/dialog';
import { ConversationTasksPanel } from './ConversationTasksPanel';
import { TaskItIcon } from './task-it';

/** Beside a conversation's title: its tasks, counted; a click lists them in a dialog. */
export function ConversationTasksButton({
  tasks,
  title,
  onShowMessage,
}: {
  /** The conversation's tasks (`useConversationTasks`), as its host already holds them. */
  tasks: Task[];
  /** The conversation's title, under the dialog's. */
  title?: string | null;
  /** Select a message in the conversation (the one a task was made from). */
  onShowMessage: (messageId: string) => void;
}) {
  const { t } = useLingui();
  const [open, setOpen] = useState(false);
  if (tasks.length === 0) return null;
  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        title={t`Tasks of this conversation`}
        data-testid="conversation-tasks-button"
        className="inline-flex h-7 shrink-0 items-center gap-1.5 rounded-md border border-border bg-muted/30 px-2.5 text-xs font-medium text-foreground hover:bg-muted"
      >
        <TaskItIcon className="h-3.5 w-3.5" />
        <Trans>Tasks</Trans>
        <span className="rounded-full bg-primary px-1.5 text-[10px] font-semibold leading-4 text-primary-foreground">
          {tasks.length}
        </span>
      </button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="max-w-lg" data-testid="conversation-tasks-dialog">
          <DialogHeader>
            <DialogTitle>{t`Tasks · ${tasks.length}`}</DialogTitle>
            {title && <DialogDescription>{title}</DialogDescription>}
          </DialogHeader>
          <div className="-mx-2 max-h-[60vh] overflow-y-auto">
            <ConversationTasksPanel
              tasks={tasks}
              onOpen={() => setOpen(false)}
              onShowMessage={(id) => {
                setOpen(false);
                onShowMessage(id);
              }}
            />
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}
