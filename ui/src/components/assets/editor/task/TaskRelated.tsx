import { useEffect, useState } from 'react';
import { File as FileIcon, Folder as FolderIcon, Plus, X } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import { dataContext, fsManager, TypeId, VFSPath, type Task } from '@sdk';
import { RelatedItems, type RelatedItem } from '@src/components/related-items/RelatedItems';
import type { RelatedGroup } from '@src/components/related-items/related-filter';
import { Button } from '@src/components/ui/button';
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuTrigger } from '@src/components/ui/dropdown-menu';
import { cn } from '@src/lib/utils';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { AttachmentIcon } from './TaskAttachments';
import { type Attachment, attachmentKey, attachmentTitle, looksLikeFolder } from './task-attachments-utils';
import { useTaskAttachments } from './use-task-attachments';

/** Every message about a task carries it, and every task has its project: there when asked for. */
const STARTS_HIDDEN: readonly RelatedGroup[] = ['messages', 'project'];

/** When each file or folder last changed, by its key, for those on this machine: read from the folder it is in. */
function useAttachmentDates(task: Task, attachments: Attachment[], localPath: (a: Attachment) => Promise<string | null>) {
  const [dates, setDates] = useState<ReadonlyMap<string, Date>>(new Map());
  const owner = task.typeId.toString();
  // By content: every save of the task brings the same files in a new array.
  const files = JSON.stringify(attachments);
  useEffect(() => {
    let stale = false;
    const dateOf = async (a: Attachment): Promise<[string, Date] | null> => {
      const machine = dataContext.computeNode?.typeId;
      const local = a.vfs ? null : await localPath(a);
      const at = a.vfs
        ? await fsManager.getInfo(new TypeId(owner), a.vfs)
        : local && machine && (await fsManager.getInfo(machine, VFSPath.fromMachinePath(local, machine).entitySubPath));
      return at && at.last_modified ? [attachmentKey(a), new Date(at.last_modified * 1000)] : null;
    };
    void Promise.all((JSON.parse(files) as Attachment[]).map(dateOf)).then((found) => {
      if (!stale) setDates(new Map(found.filter((each) => each !== null)));
    });
    return () => {
      stale = true;
    };
  }, [owner, files, localPath]);
  return dates;
}

/**
 * What a task is linked to, on its own page: the conversation it is discussed in first (with the way to write
 * there), then its other conversations, sessions, tasks and documents, together with its files and folders —
 * which are added with +, or dropped anywhere on the section.
 */
export function TaskRelated({ task, save }: { task: Task; save: (patch: Partial<Task>) => Promise<void> }) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const { attachments, isGit, localPath, openEntry, removeEntry, pickAndAdd, dragOver, dropProps } = useTaskAttachments(
    task,
    save,
  );
  const dates = useAttachmentDates(task, attachments, localPath);
  const conversationId = task.conversationId;

  const files = attachments.map((a): RelatedItem => {
    const key = attachmentKey(a);
    const git = isGit(a);
    const open = () => void openEntry(a);
    return {
      key,
      group: 'files',
      icon: <AttachmentIcon task={task} attachment={a} git={git} onOpen={open} />,
      name: a.label,
      type: git || looksLikeFolder(a.label) ? t`Folder` : t`File`,
      updated: dates.get(key),
      title: attachmentTitle(a),
      open,
      action: (
        <button
          type="button"
          onClick={() => removeEntry(key)}
          className="hidden shrink-0 rounded p-0.5 text-muted-foreground hover:bg-destructive/10 hover:text-destructive group-focus-within:block group-hover:block"
          title={t`Remove`}
          aria-label={t`Remove`}
        >
          <X className="h-3.5 w-3.5" />
        </button>
      ),
    };
  });

  return (
    <div
      className={cn(
        'transition-colors',
        dragOver && 'bg-primary/5 outline-dashed outline-2 -outline-offset-4 outline-primary/40',
      )}
      {...dropProps}
      data-testid="task-attachments-drop"
    >
      <RelatedItems
        typeId={task.typeId}
        place="task"
        startsHidden={STARTS_HIDDEN}
        extra={files}
        pinned={
          conversationId
            ? {
                typeid: `conversation-${conversationId}`,
                action: (
                  <Button
                    variant="outline"
                    size="sm"
                    className="h-7 border-primary text-primary"
                    title={t`Message about this task`}
                    onClick={() => navigation.openDock(DockPointer.forConversation(conversationId))}
                    data-testid="task-related-message"
                  >
                    <Trans>Message</Trans>
                  </Button>
                ),
              }
            : null
        }
        headerActions={
          <DropdownMenu>
            <DropdownMenuTrigger asChild>
              <button
                type="button"
                className="rounded p-0.5 text-muted-foreground hover:bg-muted hover:text-foreground"
                title={t`Add file or folder`}
                aria-label={t`Add file or folder`}
                data-testid="task-attachments-add"
              >
                <Plus className="h-3.5 w-3.5" />
              </button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="start" className="w-44">
              <DropdownMenuItem onSelect={() => void pickAndAdd('file')}>
                <FileIcon className="h-4 w-4 text-muted-foreground" /> <Trans>File…</Trans>
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={() => void pickAndAdd('folder')}>
                <FolderIcon className="h-4 w-4 text-muted-foreground" /> <Trans>Folder…</Trans>
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        }
        emptyHint={<Trans>Drag files or folders here, or use the + button</Trans>}
      />
    </div>
  );
}
