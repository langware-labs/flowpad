import type { ReactNode } from 'react';

/**
 * The interactive tab header — the ProcessToolbar row above the Claude pane.
 * Pure arrangement: the stateful ProcessToolbar builds each control once and
 * hands the nodes here. One layout for every surface, Vibe included; what
 * differs per surface (Restart is terminal-only) is decided by what the slots hold.
 */

// bg-background (not bg-muted) so this header reads as one surface with the
// active tab above it — the selected tab flows straight into the terminal body.
// Shared with PaneBar so both terminal header rows stay in lockstep.
const ROW_SURFACE = 'border-b bg-background px-2 py-1';
export const ROW = `flex items-center gap-0.5 ${ROW_SURFACE}`;

// Three columns: the sides take at least their content and split what is left
// evenly, so the title sits centered while both sides fit, slides aside when
// one side is wider, and truncates rather than overlap a side's buttons.
const HEADER_GRID = 'grid grid-cols-[minmax(max-content,1fr)_minmax(0,auto)_minmax(max-content,1fr)] items-center gap-0.5';

interface HeaderSlots {
  /** Left: + New, then Dismiss while the session needs its person (Restart instead, in an embedded terminal, which has no title). */
  leading: ReactNode;
  /** Entity title (and Restart beside it) — centered in the row, never over the sides' buttons. */
  title: ReactNode;
  /** Right cluster: source chips, then the SessionAnchor ([Fork] | [Vibe] [menu]) last. */
  right: ReactNode;
}

/** [leading] — (centered title) — [right]. Share + Bookmark are
 *  deliberately absent — the top navigation bar already carries them for
 *  whatever it is addressing, and a second copy on the same screen is pure
 *  duplication. */
export function InteractiveTabHeader({ leading, title, right }: HeaderSlots) {
  return (
    <div data-testid="process-toolbar" className={`${HEADER_GRID} ${ROW_SURFACE} shrink-0`}>
      <div className="flex items-center">{leading}</div>
      <div className="flex min-w-0 justify-center">{title}</div>
      <div className="flex items-center justify-end gap-0.5">{right}</div>
    </div>
  );
}
