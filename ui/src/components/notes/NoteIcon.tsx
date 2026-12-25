import type { Annotation } from '@sdk';
import { FlowIcon } from '@sdk/react/FlowIcon';
import { noteIcon, type PickedIcon } from '@src/hooks/use-entity-notes';
import { noteSwatchHex } from './note-palette';
import { StickyNoteShape } from './StickyNoteShape';

/** A picked icon in its colour: the swatch tone, readable on both themes. */
export function ColoredIcon({ icon, color, size = 14 }: PickedIcon & { size?: number }) {
  return (
    <FlowIcon
      icon={icon}
      size={size}
      color={color ? noteSwatchHex(color) : undefined}
      className={color ? 'shrink-0' : 'shrink-0 text-muted-foreground'}
      data-testid="colored-icon"
    />
  );
}

/** What a note is drawn as: the icon picked for it, else the sticky note in its colour. */
export function NoteIcon({ note, size }: { note: Annotation; size: number }) {
  const { icon, color } = noteIcon(note);
  return icon ? (
    <ColoredIcon icon={icon} color={color} size={size} />
  ) : (
    <StickyNoteShape color={color ?? undefined} size={size} />
  );
}
