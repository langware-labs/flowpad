import { useMemo, useSyncExternalStore, useState } from 'react';
import type { DragEvent } from 'react';
import { Check, Group, Ungroup } from 'lucide-react';
import { t } from '@lingui/core/macro';
import { Trans, useLingui } from '@lingui/react/macro';
import { Conversation, Project, TypeId } from '@sdk';
import { applyProjectToConversation } from '@src/components/conversation/apply-project-choice';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@src/components/ui/dropdown-menu';
import { useEntity } from '@src/hooks/entity-hooks';
import { useProjects } from '@src/hooks/use-projects';
import { errorMessage } from '@src/lib/error-message';
import { cn } from '@src/lib/utils';
import { notify } from '@src/notifications';
import { groupConversation } from './stream-inbox-api';

/** Group a conversation under another, move it, or take it out (null). The menu's Ungroup and
 *  every drop end here; the list follows the conversation's own change. */
export async function setGroup(conversationId: string, parentId: string | null): Promise<void> {
  try {
    await groupConversation(conversationId, parentId);
  } catch (error) {
    notify.warning({ title: errorMessage(error, t`This conversation could not be grouped`), id: 'stream-inbox-group' });
  }
}

// ── The row being dragged ─────────────────────────────────────────────────────
// A drag-over cannot read what is dragged, so the row says it here when its drag starts.

interface Dragged {
  id: string;
  /** The group it is in now, when it is a child. */
  parentId: string | null;
  /** A parent stays a parent: a group has one level. */
  hasChildren: boolean;
}

let dragged: Dragged | null = null;
const watchers = new Set<() => void>();
const setDragged = (next: Dragged | null) => {
  dragged = next;
  watchers.forEach((notifyWatcher) => notifyWatcher());
};
const watch = (onChange: () => void) => {
  watchers.add(onChange);
  return () => void watchers.delete(onChange);
};

/** Where the dragged row would land if dropped on `targetId` (a child stands for its parent); null = nowhere. */
function landing(targetId: string, targetParentId: string | null): string | null {
  if (!dragged || dragged.hasChildren || dragged.id === targetId) return null;
  const parent = targetParentId ?? targetId;
  return parent === dragged.id || parent === dragged.parentId ? null : parent;
}

/** The drag and drop of one Stream Inbox row: it can be picked up, and another row can be dropped on it. */
export function useGroupDrag(enabled: boolean, conv: { id: string; parentId: string | null; hasChildren: boolean }) {
  const [over, setOver] = useState(false);
  if (!enabled || !conv.id) return { over: false, handlers: {} };
  const accepts = () => landing(conv.id, conv.parentId);
  return {
    over,
    handlers: {
      draggable: true,
      onDragStart: (event: DragEvent) => {
        event.dataTransfer.effectAllowed = 'move';
        event.dataTransfer.setData('text/plain', conv.id);
        setDragged(conv);
      },
      onDragEnd: () => setDragged(null),
      onDragOver: (event: DragEvent) => {
        if (!accepts()) return;
        event.preventDefault();
        event.dataTransfer.dropEffect = 'move';
        setOver(true);
      },
      onDragLeave: (event: DragEvent) => {
        // Leaving for one of the row's own chips is not leaving the row.
        if (!event.currentTarget.contains(event.relatedTarget as Node | null)) setOver(false);
      },
      onDrop: (event: DragEvent) => {
        const parent = accepts();
        const moved = dragged?.id;
        setOver(false);
        setDragged(null);
        if (!parent || !moved) return;
        event.preventDefault();
        void setGroup(moved, parent);
      },
    },
  };
}

/** Shown at the foot of the list while a grouped row is dragged: dropping here takes it out of its group.
 *  It lies over the list and takes no room of its own, so no row moves under the pointer when a drag starts. */
export function UngroupDropZone() {
  const child = useSyncExternalStore(watch, () => (dragged?.parentId ? dragged.id : null));
  const [over, setOver] = useState(false);
  if (!child) return null;
  return (
    <div className="sticky bottom-0 z-10 h-0">
      <div
        data-testid="stream-inbox-ungroup-drop"
        className={cn(
          'absolute inset-x-0 bottom-0 flex h-9 items-center justify-center gap-1.5 border-y border-dashed border-primary/50 bg-background text-xs text-muted-foreground',
          over && 'bg-accent text-foreground',
        )}
        onDragOver={(event) => {
          event.preventDefault();
          event.dataTransfer.dropEffect = 'move';
          setOver(true);
        }}
        onDragLeave={() => setOver(false)}
        onDrop={(event) => {
          event.preventDefault();
          setOver(false);
          setDragged(null);
          void setGroup(child, null);
        }}
      >
        <Ungroup aria-hidden className="size-3.5" />
        <Trans>Drop here to ungroup</Trans>
      </div>
    </div>
  );
}

// ── What a row shows ──────────────────────────────────────────────────────────

/** On a grouped row: says which conversation it sits under, and opens the way out. */
export function GroupMark({ conversationId, parentId }: { conversationId: string; parentId: string }) {
  const { t: tr } = useLingui();
  const parentTypeId = useMemo(() => new TypeId(Conversation.type, parentId), [parentId]);
  const { data: parent } = useEntity<Conversation>(parentTypeId);
  const label = parent?.title ? tr`Grouped under ${parent.title}` : tr`Grouped`;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          title={label}
          aria-label={label}
          data-testid="stream-inbox-row-group-mark"
          className="me-1 inline-flex size-5 items-center justify-center rounded align-[-4px] text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
          onClick={(event) => event.stopPropagation()}
        >
          <Group aria-hidden className="size-3.5" />
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-40" onClick={(event) => event.stopPropagation()}>
        <DropdownMenuItem data-testid="stream-inbox-row-ungroup" onSelect={() => void setGroup(conversationId, null)}>
          <Ungroup aria-hidden className="me-2 size-4" />
          <Trans>Ungroup</Trans>
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

/** The projects a conversation can move to. Mounted only while the list is open, so a closed chip
 *  reads no project list. */
function ProjectChoices({ projectId, choose }: { projectId: string; choose: (project: Project | null) => void }) {
  const { projects = [] } = useProjects();
  return (
    <>
      {projects
        .filter((project) => project.id === projectId || (!project.hidden && !project.scratch))
        .map((project) => (
          <DropdownMenuItem key={project.id} onSelect={() => project.id !== projectId && choose(project)}>
            <span className="min-w-0 flex-1 truncate">{project.displayName}</span>
            {project.id === projectId && <Check aria-hidden className="ms-2 size-4 shrink-0" />}
          </DropdownMenuItem>
        ))}
      <DropdownMenuSeparator />
      <DropdownMenuItem data-testid="stream-inbox-row-no-project" onSelect={() => choose(null)}>
        <Trans>No project</Trans>
      </DropdownMenuItem>
    </>
  );
}

/** The conversation's project on its row; pressing it lists the projects to move it to. */
export function RowProjectChip({ conversationId, projectId }: { conversationId: string; projectId: string }) {
  const { t } = useLingui();
  const projectTypeId = useMemo(() => new TypeId(Project.type, projectId), [projectId]);
  const { data: current } = useEntity<Project>(projectTypeId);
  const ProjectIcon = iconForType(Project.type);
  if (!current) return null;
  const choose = (project: Project | null) =>
    void applyProjectToConversation(conversationId, project).catch((error) =>
      notify.warning({ title: errorMessage(error, t`The project could not be changed`), id: 'stream-inbox-project' }),
    );
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <button
          type="button"
          title={t`Project: ${current.displayName}`}
          data-testid="stream-inbox-row-project"
          className="me-1 inline-flex max-w-40 items-center gap-1 rounded border border-border bg-muted/40 px-1 py-px align-middle text-[10px] font-semibold text-muted-foreground hover:bg-accent hover:text-foreground focus-visible:ring-2 focus-visible:ring-ring"
          onClick={(event) => event.stopPropagation()}
        >
          <ProjectIcon aria-hidden className="size-3 shrink-0" />
          <span className="truncate">{current.displayName}</span>
        </button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="max-h-72 w-56" onClick={(event) => event.stopPropagation()}>
        <ProjectChoices projectId={projectId} choose={choose} />
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
