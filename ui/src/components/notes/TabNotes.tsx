import { useMemo, useState } from 'react';
import { AgenticProcess, type Annotation } from '@sdk';
import { useLingui } from '@lingui/react/macro';
import { Popover, PopoverAnchor, PopoverContent } from '@src/components/ui/popover';
import {
  addNote,
  clearTabColor,
  deleteNote,
  saveNote,
  setTabMark,
  notesByTarget,
  useNotesAndMarks,
  type NoteTarget,
} from '@src/hooks/use-entity-notes';
import { noteColor } from './note-palette';
import { NoteCard, NoteComposer, NotesList } from './NoteViews';
import { StickyNoteShape } from './StickyNoteShape';
import { sendPromptToProcess } from '@src/terminal/send-prompt';

/** What the strip's one notes popover is showing, and for which chip. */
export type TabNotesView =
  | { key: string; mode: 'compose' }
  | { key: string; mode: 'list' }
  | { key: string; mode: 'note'; noteId: string };

/** The chip drags on pointer-down and selects on click; a notes press must do neither. */
const stop = (e: React.SyntheticEvent) => e.stopPropagation();

/** After the tab name: the newest note's colour and how many notes the entity has. */
export function TabNotesBadge({ notes, onClick }: { notes: readonly Annotation[]; onClick: () => void }) {
  const { t } = useLingui();
  if (notes.length === 0) return null;
  const label = t`${notes.length} notes`;
  const color = noteColor(notes[0].data?.color).token;
  return (
    <button
      type="button"
      title={label}
      aria-label={label}
      data-testid="tab-notes-badge"
      data-note-color={color}
      onPointerDown={stop}
      onClick={(e) => {
        stop(e);
        onClick();
      }}
      className="relative inline-flex shrink-0 items-center"
    >
      <StickyNoteShape color={color} size={18} />
      <span className="absolute inset-0 flex items-center justify-center pb-[3px] pe-[3px] text-[10px] font-bold text-black/70">
        {notes.length}
      </span>
    </button>
  );
}

/**
 * The strip's ONE notes popover, anchored to the chip that opened it. A Radix
 * Popover, not the chip's hover tooltip: a tooltip closes the moment the
 * pointer leaves, which would eat a note being typed.
 */
export function TabNotesPopover({
  view,
  target,
  notes,
  mark,
  anchor,
  onView,
  onClose,
}: {
  view: TabNotesView;
  target: NoteTarget;
  /** This entity's notes, newest first — from the strip's one notes query. */
  notes: readonly Annotation[];
  /** The tab's colour mark, if it has one. */
  mark?: Annotation;
  anchor: HTMLElement | null;
  onView: (view: TabNotesView) => void;
  onClose: () => void;
}) {
  const { t } = useLingui();
  const anchorRef = useMemo(() => ({ current: anchor }), [anchor]);
  const note = view.mode === 'note' ? notes.find((n) => n.id === view.noteId) : undefined;
  if (!anchor) return null;
  return (
    <Popover open onOpenChange={(open) => !open && onClose()}>
      <PopoverAnchor virtualRef={anchorRef as React.RefObject<HTMLElement>} />
      <PopoverContent side="bottom" align="start" className="w-80 p-0" data-testid="tab-notes-popover">
        {view.mode === 'compose' && (
          <NoteComposer
            onCancel={onClose}
            onSave={async (content, color) => {
              if (!content) {
                // No text: the colour marks the tab — one click to colour it; no colour clears the mark.
                if (color) await setTabMark(target, color, mark);
                else if (mark) await clearTabColor(mark);
                onClose();
                return;
              }
              await addNote(target, content, color ?? 'gray');
              onView({ key: view.key, mode: 'list' });
            }}
          />
        )}
        {view.mode === 'list' && (
          <NotesList
            title={t`Notes · ${target.name}`}
            notes={notes}
            onAdd={() => onView({ key: view.key, mode: 'compose' })}
            onPick={(n) => onView({ key: view.key, mode: 'note', noteId: n.id })}
            onSend={
              target.typeId.type === AgenticProcess.type
                ? (n) => {
                    // A tab note sent to its session is used up: prompt, then delete.
                    void sendPromptToProcess(target.typeId.id, n.content ?? '').then(async (sent) => {
                      if (!sent) return;
                      await deleteNote(n);
                      if (notes.length <= 1) onClose();
                    });
                  }
                : undefined
            }
          />
        )}
        {view.mode === 'note' && note && (
          <NoteCard
            note={note}
            onSave={(patch) => saveNote(note, patch)}
            onDelete={async () => {
              await deleteNote(note);
              onView({ key: view.key, mode: notes.length > 1 ? 'list' : 'compose' });
            }}
            onClose={() => onView({ key: view.key, mode: 'list' })}
          />
        )}
      </PopoverContent>
    </Popover>
  );
}

/** The same notes badge for a view's own header (a session's top bar): the tab's
 *  notes, seen where the user is working; a click opens them in the same popover. */
export function EntityNotesBadge({ target }: { target: NoteTarget }) {
  const { notes: all, marks } = useNotesAndMarks();
  const key = target.typeId.toString();
  const notes = useMemo(() => notesByTarget(all).get(key) ?? [], [all, key]);
  const mark = useMemo(() => notesByTarget(marks).get(key)?.[0], [marks, key]);
  const [anchor, setAnchor] = useState<HTMLElement | null>(null);
  const [view, setView] = useState<TabNotesView | null>(null);
  if (notes.length === 0) return null;
  return (
    <span ref={setAnchor} className="pointer-events-auto inline-flex" data-testid="header-notes-badge">
      <TabNotesBadge notes={notes} onClick={() => setView({ key, mode: 'list' })} />
      {view && (
        <TabNotesPopover
          view={view}
          target={target}
          notes={notes}
          mark={mark}
          anchor={anchor}
          onView={setView}
          onClose={() => setView(null)}
        />
      )}
    </span>
  );
}
