import React, { useRef, type ReactNode } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { X } from 'lucide-react';
import { useIcon } from '@sdk/react/hooks/useIcon';
import { IconGrid } from '@src/components/ui/icon-picker';
import { PopoverClose } from '@src/components/ui/popover';
import { noteSwatchHex, type NoteColorToken } from './note-palette';
import { NoteColorPicker } from './NoteViews';

const optionOf = (e: React.MouseEvent) => (e.target as Element).closest('[role="option"]');

/**
 * Picks an icon and its colour — a tab's, a quick prompt's: the note swatches, a search over every icon,
 * and Reset back to the icon it has by default. Only the grid scrolls. Lives in a `PopoverContent`,
 * which its X closes, and so does a double click on an icon or a colour.
 */
export function IconColorPicker({
  icon,
  color,
  typeIcon,
  typeTitle,
  action,
  onChange,
  onReset,
}: {
  /** The picked icon; `null` while the default one shows. */
  icon: string | null;
  color: NoteColorToken | null;
  /** The default icon and its name — what Reset goes back to. */
  typeIcon: React.ReactNode;
  typeTitle: string;
  /** Stands beside the icon search. */
  action?: ReactNode;
  onChange: (icon: string | null, color: NoteColorToken | null) => void;
  onReset: () => void;
}) {
  const { t } = useLingui();
  const closeRef = useRef<HTMLButtonElement>(null);
  const { icon: drawn } = useIcon(icon);
  const ownColors = drawn.kind === 'asset' && !drawn.tintable;
  return (
    <div
      className="w-[344px] p-2"
      data-testid="icon-color-picker"
      // The first click of a double click picks. Its second click, or a click on what is already picked, must
      // not toggle the pick off: No color and Reset do that.
      onClickCapture={(e) => {
        const option = optionOf(e);
        if (option && (e.detail > 1 || option.getAttribute('aria-selected') === 'true')) e.stopPropagation();
      }}
      onDoubleClick={(e) => optionOf(e) && closeRef.current?.click()}
    >
      <div className="mb-2 flex items-center justify-between">
        <fieldset
          disabled={ownColors}
          title={ownColors ? t`This icon has its own colors` : undefined}
          // The buttons let the pointer through, so the reason shows and not the name of a colour.
          className="disabled:opacity-40 [&:disabled_button]:pointer-events-none"
        >
          <NoteColorPicker value={color} onChange={(next) => onChange(icon, next)} />
        </fieldset>
        <PopoverClose
          ref={closeRef}
          title={t`Close`}
          aria-label={t`Close`}
          data-testid="icon-color-close"
          className="rounded p-0.5 text-muted-foreground hover:bg-muted hover:text-foreground"
        >
          <X className="h-4 w-4" />
        </PopoverClose>
      </div>
      <IconGrid
        value={icon}
        onChange={(next) => onChange(next, color)}
        action={action}
        gridClassName="h-64 max-h-none grid-cols-10 gap-0 overflow-x-hidden [&>button]:h-8 [&>button]:w-8"
        color={color ? noteSwatchHex(color) : undefined}
      />
      <div className="mt-2 border-t border-border pt-1.5">
        <button
          type="button"
          data-testid="icon-color-reset"
          className="flex items-center gap-1.5 rounded px-1.5 py-0.5 text-[11px] text-muted-foreground hover:bg-muted hover:text-foreground"
          onClick={onReset}
        >
          {typeIcon}
          <Trans>Reset to {typeTitle}</Trans>
        </button>
      </div>
    </div>
  );
}
