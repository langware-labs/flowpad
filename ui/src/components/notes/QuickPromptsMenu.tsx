import { useMemo, useRef, useState, type ComponentProps } from 'react';
import { Annotation } from '@sdk';
import { Trans, useLingui } from '@lingui/react/macro';
import { Check, FolderPlus, Pencil, Plus, Trash2, User } from 'lucide-react';
import { BrowseableTree } from '@src/components/browseable-tree/BrowseableTree';
import { groupRoot } from '@src/components/browseable-tree/adapters/groupRoot';
import { MakeIconButton } from '@src/components/icons/MakeIconButton';
import { ProjectIcon } from '@src/components/project/ProjectIcon';
import { useMenuDialogs } from '@src/components/ui/browseable-menu';
import { useGroupTreeRefresh } from '@src/hooks/useGroupTreeRefresh';
import { HoverCard, HoverCardContent, HoverCardTrigger } from '@src/components/ui/hover-card';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { useAuth } from '@src/hooks/useAuth';
import {
  addQuickPrompt,
  deleteNote,
  noteIcon,
  noteTitle,
  quickPromptMatch,
  quickPromptTime,
  reorderQuickPrompt,
  saveNote,
  sortQuickPrompts,
  touchQuickPrompt,
  useQuickPrompts,
} from '@src/hooks/use-entity-notes';
import { animateGlow } from '@src/lib/animate-glow';
import { cn } from '@src/lib/utils';
import { formatTimeAgoShort } from '@src/utils/format-time-ago';
import { IconColorPicker } from './IconColorPicker';
import { DEFAULT_NOTE_COLOR, noteColor, type NoteColorToken } from './note-palette';
import { NoteIcon } from './NoteIcon';
import { StickyNoteShape } from './StickyNoteShape';

/** The folder tree the quick prompts live in (docs/entities-groups.md). */
export const QUICK_PROMPTS_NAMESPACE = 'quick-prompts';
const EXPANDED_KEY = 'flowpad.quickPrompts.expanded';
const LEAF_TYPES = [Annotation.type];

/**
 * The quick prompts of the terminal bar and of Vibe's composer: saved notes (yours, and this project's)
 * that one click types into the session and submits. A Popover, not a tooltip — the inline box must survive the pointer leaving.
 * Folders, moving and the manual order all come from the generic groups layer (`groupRoot`).
 */
export function QuickPromptsMenu({
  projectId,
  lastPromptText,
  isActive,
  onSend,
}: {
  projectId?: string | null;
  /** The session's last prompt — offered at the bottom to save as a quick prompt (never sent from there). */
  lastPromptText?: string | null;
  /** The worker's status, kept as a dot on the button (it replaced the status LED). Left out: no dot. */
  isActive?: boolean;
  onSend: (text: string) => void;
}) {
  const { t } = useLingui();
  const { user } = useAuth();
  const [open, setOpen] = useState(false);
  const prompts = useQuickPrompts({ userId: user?.id, projectId }, open);
  const last = lastPromptText?.trim() ?? '';
  const offerLast = !!last && !!user?.id && !prompts.some((p) => (p.content ?? '').trim() === last);

  const run = (note: Annotation) => {
    onSend(note.content ?? '');
    setOpen(false);
    void touchQuickPrompt(note);
  };
  // Prompts added here whose row is not drawn yet: it glows once when it appears.
  const added = useRef(new Set<string>());
  const saveMine = (text: string) => {
    if (!user?.id) return;
    added.current.add(addQuickPrompt(text, { type: 'user', id: user.id, name: user.name ?? '' }, prompts).id);
  };

  const { requestName, confirm, dialogs, open: asking } = useMenuDialogs();
  // The tree's rows outlive a render, so they reach the current `run` through a ref.
  const runRef = useRef(run);
  runRef.current = run;
  const leafMatch = useMemo(() => quickPromptMatch({ userId: user?.id, projectId }), [user?.id, projectId]);
  const tree = useMemo(
    () =>
      groupRoot({
        namespace: QUICK_PROMPTS_NAMESPACE,
        label: t`Quick prompts`,
        leafTypes: LEAF_TYPES,
        leafMatch,
        order: {
          sort: (members) => sortQuickPrompts(members as Annotation[]),
          reorder: (siblings, dragId, anchor) => reorderQuickPrompt(siblings as Annotation[], dragId, anchor),
        },
        leafToBrowseable: (entity) => {
          const note = entity as Annotation;
          return {
            label: noteTitle(note),
            pointer: null,
            content: (
              <QuickPromptRow
                note={note}
                added={added.current}
                onRun={() => runRef.current(note)}
                onLeave={() => setOpen(false)}
              />
            ),
          };
        },
        requestName,
        confirm,
      }),
    [leafMatch, requestName, confirm, t],
  );
  const roots = useMemo(() => [tree.root], [tree]);
  useGroupTreeRefresh(tree.root.id, LEAF_TYPES, open, leafMatch);

  return (
    <Popover open={open} onOpenChange={(next) => (next || !asking) && setOpen(next)}>
      <PopoverTrigger asChild>
        <button
          type="button"
          title={t`Quick prompts`}
          aria-label={t`Quick prompts`}
          data-testid="quick-prompts-button"
          className="relative inline-flex h-6 w-6 items-center justify-center rounded hover:bg-muted"
        >
          <StickyNoteShape size={14} />
          {isActive !== undefined && (
            <span
              className={`absolute -bottom-0.5 -right-0.5 h-1.5 w-1.5 rounded-full ${isActive ? 'bg-emerald-500' : 'bg-red-500'}`}
            />
          )}
        </button>
      </PopoverTrigger>
      <PopoverContent
        side="top"
        align="start"
        collisionPadding={8}
        // Grows up from the button to the whole room above it; the list scrolls only past that.
        className="flex w-max min-w-80 max-w-[min(36rem,70vw)] flex-col p-0"
        data-testid="quick-prompts-popover"
      >
        <div className="flex items-center gap-1.5 border-b border-border px-3 py-2">
          <p className="min-w-0 flex-1 truncate text-sm font-semibold text-foreground">
            <Trans>Quick prompts</Trans>
          </p>
          <span className="text-[10px] text-muted-foreground">
            <Trans>Click to run · drag to order</Trans>
          </span>
          <button
            type="button"
            title={t`New folder`}
            aria-label={t`New folder`}
            onClick={() => void tree.newFolder()}
            data-testid="quick-prompts-new-folder"
            className={ROW_BUTTON}
          >
            <FolderPlus className="h-3.5 w-3.5" />
          </button>
        </div>
        {/* One text size for the whole list: a tree row sets its own, smaller one. */}
        <div className="scroll-p-2 space-y-0.5 overflow-y-auto p-1.5 text-sm [&_[role=treeitem]]:text-sm">
          {prompts.length === 0 && (
            <p className="px-1.5 py-2 text-muted-foreground">
              <Trans>No quick prompts yet. Type one below and press Enter.</Trans>
            </p>
          )}
          {open && <BrowseableTree roots={roots} activePointer={null} persistKey={EXPANDED_KEY} rootless />}
          <div className="mt-1 flex items-center gap-1.5 border-t border-border px-1.5 pt-2">
            <ScopeIcon project={false} />
            <PromptBox
              data-testid="quick-prompt-input"
              // w-0: a long line wraps here instead of widening the menu as it is typed.
              className="w-0"
              placeholder={t`Add new quick prompt…`}
              onEnter={(text, box) => {
                if (!text) return;
                saveMine(text);
                box.value = '';
              }}
            />
          </div>
          {offerLast && (
            <HoverCard openDelay={300} closeDelay={0}>
              <HoverCardTrigger asChild>
                <button
                  type="button"
                  onClick={() => saveMine(last)}
                  data-testid="quick-prompt-last"
                  // w-0 + min-w-full: fills the menu without its long text setting the menu's width.
                  className="mt-1 flex w-0 min-w-full items-center gap-1.5 rounded px-1.5 py-1.5 text-start text-muted-foreground hover:bg-muted"
                >
                  <Plus className="h-3 w-3 shrink-0" />
                  <span className="shrink-0">
                    <Trans>Last in this session:</Trans>
                  </span>
                  <span className="min-w-0 flex-1 truncate text-foreground">{last}</span>
                </button>
              </HoverCardTrigger>
              <HoverCardContent
                side="right"
                align="end"
                className="w-[28rem] max-w-[90vw] p-0"
                data-testid="quick-prompt-last-card"
              >
                <div className="border-b border-border px-3 py-2">
                  <p className="text-sm font-semibold text-foreground">
                    <Trans>Save as a quick prompt</Trans>
                  </p>
                  <p className="text-xs text-muted-foreground">
                    <Trans>Click to keep this session&apos;s last prompt. It is saved, not run.</Trans>
                  </p>
                </div>
                <p className="max-h-72 overflow-y-auto whitespace-pre-wrap break-words px-3 py-2 text-sm leading-relaxed text-foreground">
                  {last}
                </p>
              </HoverCardContent>
            </HoverCard>
          )}
        </div>
      </PopoverContent>
      {dialogs}
    </Popover>
  );
}

const ROW_BUTTON = 'shrink-0 rounded p-0.5 text-muted-foreground hover:bg-muted hover:text-foreground';

/** One saved prompt: click runs it, its icon picks its icon and colour, the pencil edits its text in place,
 *  and delete takes two clicks. */
function QuickPromptRow({
  note,
  added,
  onRun,
  onLeave,
}: {
  note: Annotation;
  added: Set<string>;
  onRun: () => void;
  /** Another chat is about to take this one's place: close the menu. */
  onLeave: () => void;
}) {
  const { t } = useLingui();
  const [editing, setEditing] = useState(false);
  // Delete takes two clicks: the first arms it (the bin turns into a check), the second deletes.
  const [armed, setArmed] = useState(false);
  const { icon, color } = noteIcon(note);
  const setIcon = (nextIcon: string | null, nextColor: NoteColorToken | null) =>
    void saveNote(note, { data: { icon: nextIcon, color: nextColor } });
  const deleteLabel = armed ? t`Confirm: Delete` : t`Delete`;
  const glowIfAdded = (row: HTMLDivElement | null) => {
    const line = row?.closest<HTMLElement>('[role="treeitem"]');
    if (!line || !added.delete(note.id)) return;
    // The new row is at the top, the box it was typed in at the bottom: a long list has to scroll to it.
    line.scrollIntoView({ block: 'nearest' });
    animateGlow(line);
  };

  return (
    <div ref={glowIfAdded} data-testid="quick-prompt-row" className="flex w-full items-center gap-2">
      <ScopeIcon project={note.target_type === 'project'} projectId={note.target_id} />
      <Popover>
        <PopoverTrigger asChild>
          <button
            type="button"
            title={t`Change icon`}
            aria-label={t`Change icon`}
            data-testid="quick-prompt-icon"
            className="flex shrink-0 rounded hover:bg-muted"
          >
            <NoteIcon note={note} size={22} />
          </button>
        </PopoverTrigger>
        <PopoverContent side="top" align="start" className="w-[344px] p-2">
          <IconColorPicker
            icon={icon}
            // The sticky note always has a colour; an icon can go without.
            color={icon ? color : noteColor(color).token}
            typeIcon={<StickyNoteShape size={14} />}
            typeTitle={t`sticky note`}
            action={<MakeIconButton typeId={note.typeId} onOpen={onLeave} />}
            onChange={setIcon}
            onReset={() => setIcon(null, DEFAULT_NOTE_COLOR)}
          />
        </PopoverContent>
      </Popover>
      {editing ? (
        <PromptBox
          autoFocus
          defaultValue={note.content ?? ''}
          data-testid="quick-prompt-edit-input"
          onBlur={() => setEditing(false)}
          onEnter={(text) => {
            if (text && text !== (note.content ?? '').trim()) void saveNote(note, { content: text });
            setEditing(false);
          }}
        />
      ) : (
        <button
          type="button"
          title={note.content ?? undefined}
          onClick={onRun}
          data-testid="quick-prompt-run"
          className="flex min-w-0 flex-1 items-center text-start"
        >
          <span className="block min-w-0 flex-1 truncate text-foreground">{noteTitle(note)}</span>
        </button>
      )}
      <span className="shrink-0 text-xs text-muted-foreground">{formatTimeAgoShort(quickPromptTime(note))}</span>
      <button
        type="button"
        title={t`Edit`}
        aria-label={t`Edit`}
        onClick={() => setEditing(true)}
        data-testid="quick-prompt-edit"
        className={ROW_BUTTON}
      >
        <Pencil className="h-3 w-3" />
      </button>
      <button
        type="button"
        title={deleteLabel}
        aria-label={deleteLabel}
        onClick={() => (armed ? void deleteNote(note) : setArmed(true))}
        onPointerLeave={() => setArmed(false)}
        onBlur={() => setArmed(false)}
        data-armed={armed || undefined}
        data-testid="quick-prompt-delete"
        className={
          armed ? 'shrink-0 rounded bg-destructive/10 p-0.5 text-destructive hover:bg-destructive/20' : ROW_BUTTON
        }
      >
        {armed ? <Check className="h-3 w-3" /> : <Trash2 className="h-3 w-3" />}
      </button>
    </div>
  );
}

/** The box a prompt is written in. It keeps line breaks: Enter hands the text over, Shift+Enter adds a line. */
function PromptBox({
  onEnter,
  className,
  ...props
}: ComponentProps<'textarea'> & { onEnter: (text: string, box: HTMLTextAreaElement) => void }) {
  return (
    <textarea
      rows={1}
      onKeyDown={(e) => {
        if (e.key !== 'Enter' || e.shiftKey || e.nativeEvent.isComposing) return;
        e.preventDefault();
        onEnter(e.currentTarget.value.trim(), e.currentTarget);
      }}
      className={cn(
        'max-h-40 min-w-0 flex-1 resize-none rounded border border-border bg-transparent px-1.5 py-0.5 text-foreground outline-none [field-sizing:content] placeholder:text-muted-foreground',
        className,
      )}
      {...props}
    />
  );
}

function ScopeIcon({ project, projectId }: { project: boolean; projectId?: string | null }) {
  const { t } = useLingui();
  return (
    <span className="shrink-0 text-muted-foreground" title={project ? t`This project` : t`Mine — every project`}>
      {project ? <ProjectIcon projectId={projectId} className="h-3 w-3" /> : <User className="h-3 w-3" />}
    </span>
  );
}
