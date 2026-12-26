import { Trans } from '@lingui/react/macro';
import { fsManager, isImagePath, type Task } from '@sdk';
import { File as FileIcon, Folder as FolderIcon, GitBranch } from 'lucide-react';
import { useState } from 'react';
import { type Attachment, attachmentKey, attachmentTitle, looksLikeFolder } from './task-attachments-utils';
import { useTaskAttachments } from './use-task-attachments';

/** An attached image shows as itself, not a file glyph. Falls back to the
 *  glyph when the bytes can't be fetched (e.g. not synced yet). */
function TaskImageThumb({ task, vfs, onOpen }: { task: Task; vfs: string; onOpen: () => void }) {
  const [failed, setFailed] = useState(false);
  if (failed) return <FileIcon className="h-4 w-4 text-muted-foreground" />;
  return (
    <img
      src={fsManager.getDownloadUrl(task.typeId, vfs)}
      alt=""
      onClick={onOpen}
      onError={() => setFailed(true)}
      className="h-16 w-24 cursor-pointer rounded border object-cover"
      data-testid="task-attachment-thumb"
    />
  );
}

interface AttachmentIconProps {
  task: Task;
  attachment: Attachment;
  /** It is, or lives in, one of the project's git dependencies. */
  git: boolean;
  onOpen: () => void;
}

/** A file or folder of the task: the picture itself, else its glyph, with a git mark on a git folder. */
export function AttachmentIcon({ task, attachment: a, git, onOpen }: AttachmentIconProps) {
  const Glyph = git || looksLikeFolder(a.label) ? FolderIcon : FileIcon;
  return (
    <span className="relative flex shrink-0">
      {a.vfs && isImagePath(a.label) ? (
        <TaskImageThumb task={task} vfs={a.vfs} onOpen={onOpen} />
      ) : (
        <Glyph className="h-4 w-4 text-muted-foreground" />
      )}
      {git && (
        <GitBranch className="absolute -bottom-1 -right-1 h-2.5 w-2.5 rounded-full bg-background text-orange-500" />
      )}
    </span>
  );
}

/** A task's files and folders to look at and open, where they cannot be changed: a parent's, a received task's, on a
 *  phone. The task's own page lists them with everything else it is linked to (`TaskRelated`). */
export function TaskAttachments({ task }: { task: Task }) {
  const { attachments, isGit, openEntry } = useTaskAttachments(task);
  return (
    <div className="flex min-h-0 flex-col">
      <div className="flex items-center gap-1.5 border-b px-6 py-1.5">
        <span className="text-[10px] font-medium uppercase tracking-wide text-muted-foreground">
          <Trans>Files & Folders</Trans>
        </span>
      </div>
      <div className="flex max-h-48 flex-col gap-0.5 overflow-y-auto p-3">
        {attachments.map((a) => (
          <div key={attachmentKey(a)} className="flex items-center gap-2 rounded-md px-2 py-1.5 text-sm hover:bg-muted">
            <AttachmentIcon task={task} attachment={a} git={isGit(a)} onOpen={() => void openEntry(a)} />
            <button
              type="button"
              onClick={() => void openEntry(a)}
              className="min-w-0 flex-1 truncate text-start hover:underline"
              title={attachmentTitle(a)}
            >
              {a.label}
            </button>
          </div>
        ))}
      </div>
    </div>
  );
}
