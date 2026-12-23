import React from 'react';
import { Trans } from '@lingui/react/macro';
import { IconGrid } from '@src/components/ui/icon-picker';
import { NoteColorPicker } from '@src/components/notes/NoteViews';
import { noteSwatchHex } from '@src/components/notes/note-palette';
import { lucideByName } from '@src/lib/lucide-by-name';
import type { TabIcon } from '@src/hooks/use-entity-notes';

/** A glyph in a note colour: the swatch tone, readable on both themes. */
function tabIconColor(token: TabIcon['icon_color']): string | undefined {
  return token ? noteSwatchHex(token) : undefined;
}

/** The tab's own icon, drawn at chip size. */
export function TabOwnIcon({ value, className = 'h-3.5 w-3.5' }: { value: TabIcon; className?: string }) {
  const Icon = lucideByName(value.icon);
  const color = tabIconColor(value.icon_color);
  // The colour goes on a wrapper: a served icon draws with its own inline mask style, which a style prop would replace.
  return (
    <span
      className={`inline-flex shrink-0 ${color ? '' : 'text-muted-foreground'}`}
      style={color ? { color } : undefined}
      data-testid="tab-own-icon"
    >
      <Icon className={`shrink-0 ${className}`} />
    </span>
  );
}

/**
 * Picks the tab's icon and its colour: the note swatches, a search over every icon, and Reset back to
 * the icon the tab's type gives it. Only the grid scrolls.
 */
export function TabIconPicker({
  value,
  typeIcon,
  typeTitle,
  typeIconName,
  onChange,
}: {
  value: TabIcon | null;
  typeIcon: React.ReactNode;
  typeTitle: string;
  /** The type's own icon name: a colour picked before any icon colours that one. */
  typeIconName: string;
  onChange: (value: TabIcon | null) => void;
}) {
  const color = value?.icon_color ?? null;
  return (
    <div className="w-[344px] p-2" data-testid="tab-icon-picker">
      <div className="mb-2">
        <NoteColorPicker
          value={color}
          onChange={(c) => onChange({ icon: value?.icon ?? typeIconName, icon_color: c })}
        />
      </div>
      <IconGrid
        value={value?.icon ?? null}
        onChange={(icon) => onChange(icon ? { icon, icon_color: color } : null)}
        gridClassName="h-64 max-h-none grid-cols-10 gap-0 overflow-x-hidden [&>button]:h-8 [&>button]:w-8"
        color={tabIconColor(color)}
      />
      <div className="mt-2 border-t border-border pt-1.5">
        <button
          type="button"
          data-testid="tab-icon-reset"
          className="flex items-center gap-1.5 rounded px-1.5 py-0.5 text-[11px] text-muted-foreground hover:bg-muted hover:text-foreground"
          onClick={() => onChange(null)}
        >
          {typeIcon}
          <Trans>Reset to {typeTitle}</Trans>
        </button>
      </div>
    </div>
  );
}
