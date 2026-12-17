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
export const ROW = 'flex items-center gap-0.5 border-b bg-background px-2 py-1';

interface HeaderSlots {
  /** Left: + New (Restart instead, in an embedded terminal, which has no title). */
  leading: ReactNode;
  /** Entity title (and Restart beside it) — absolutely centered in the row so it stays put across surfaces. */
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
    <div data-testid="process-toolbar" className={`${ROW} relative shrink-0`}>
      {leading}
      {/* Centered overlay, so the title stays put whichever slots are filled.
          pointer-events-none keeps it from eating clicks on whatever sits
          beneath it; the title carries a native tooltip only, and a control in
          it (Restart) takes its clicks back itself. */}
      <div className="pointer-events-none absolute inset-x-0 flex justify-center">{title}</div>
      <div className="flex-1" />
      {right}
    </div>
  );
}
