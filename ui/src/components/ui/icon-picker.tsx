import React, { useMemo, useState } from 'react';
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@src/components/ui/tabs';
import { Input } from '@src/components/ui/input';
import { COMMON_GROUP, iconValueTag, pickableIcons } from '@sdk/icons';
import { useIconPacks } from '@sdk/react/hooks';
import { getLucideIconNames, lucideByName } from '@src/lib/lucide-by-name';
import { cn } from '@src/lib/utils';
import { humanizeType } from '@src/utils/humanize';
import { Trans, useLingui } from '@lingui/react/macro';

/**
 * IconPicker — generic, reusable two-tab icon chooser.
 *
 * Stores a single string value of either kind (rendered everywhere by
 * `FlowIcon`):
 *  - icons tab: every icon pack plus lucide, searchable. A lucide icon stores its
 *    export name, a pack's icon its tag (`brands.slack`);
 *  - emoji tab: a curated emoji grid, stores the character.
 *
 * Pure selection — zero business logic.
 */

/** Curated emoji grid. */
export const ICON_PICKER_EMOJI: readonly string[] = [
  '🚀', '⚡', '🔥', '✨', '💡', '🧠', '🎯', '🏷️',
  '📌', '📎', '📝', '📄', '📚', '🗂️', '📦', '🧰',
  '🔧', '🔨', '🛠️', '🐛', '🔍', '🔎', '🧪', '🧹',
  '✅', '☑️', '❗', '⚠️', '⛔', '🔒', '🔑', '🛡️',
  '💬', '📣', '📨', '🔔', '⏰', '📅', '🌐', '🔗',
] as const;

/** The grid of a picker that is only icons: ten columns, in a popover `w-[344px]` wide. */
export const WIDE_ICON_GRID = 'h-64 max-h-none grid-cols-10 gap-0 overflow-x-hidden [&>button]:h-8 [&>button]:w-8';

interface GridProps {
  /** Currently selected value (icon name, icon tag or emoji), or null/undefined. */
  value?: string | null;
  /** Fires with the icon's name or tag, or the emoji character. */
  onChange: (value: string | null) => void;
}

interface IconGridProps extends GridProps {
  /** Stands beside the search box. */
  action?: React.ReactNode;
  /** Overrides the grid's columns / height (the grid is the one scroller). */
  gridClassName?: string;
  /** Colour the glyphs are drawn in. */
  color?: string;
  /** What shows while no icon is picked. With it, a line above the icons names the current one. */
  unpicked?: string;
}

export interface IconPickerProps extends GridProps {
  /** Stands beside the icon search. */
  action?: React.ReactNode;
  className?: string;
}

const cell = (selected: boolean) =>
  cn('flex h-7 w-7 items-center justify-center rounded-md hover:bg-muted', selected && 'ring-2 ring-ring bg-muted');

/** The searchable icon grid — the "Icons" tab, reusable on its own. Before a search, the icons stand in groups. */
export const IconGrid: React.FC<IconGridProps> = ({ value, onChange, action, gridClassName, color, unpicked }) => {
  const { t } = useLingui();
  const [query, setQuery] = useState('');
  const packs = useIconPacks();
  const icons = useMemo(() => pickableIcons(packs, getLucideIconNames()), [packs]);
  const q = query.trim().toLowerCase();
  const shown = useMemo(
    () => (q ? icons.filter((icon) => icon.words.includes(q)).slice(0, 200) : icons.filter((icon) => icon.group)),
    [icons, q],
  );
  const selected = value ? iconValueTag(value, packs) : null;
  const titles: Record<string, string> = { [COMMON_GROUP]: t`Common`, brands: t`Brands` };
  for (const pack of packs) if (pack.mine || pack.title) titles[pack.kind] = pack.mine ? t`My icons` : pack.title!;

  return (
    <div className="space-y-2">
      <div className="flex items-center gap-1">
        <Input
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder={t`Search ${icons.length.toLocaleString()} icons`}
          className="h-7 text-xs"
          aria-label={t`Search icons`}
        />
        {action}
      </div>
      {unpicked && (
        <div className="flex gap-1.5 px-1 text-[11px]" data-testid="icon-current">
          <span className="shrink-0 text-muted-foreground">
            <Trans>Current</Trans>
          </span>
          <span className="truncate" title={value || undefined}>
            {value ? (icons.find((icon) => icon.tag === selected)?.name ?? value) : unpicked}
          </span>
        </div>
      )}
      <div
        role="listbox"
        aria-label={t`Icon`}
        className={cn('grid max-h-40 grid-cols-8 content-start gap-1 overflow-y-auto p-0.5', gridClassName)}
        style={color ? { color } : undefined}
      >
        {shown.map((icon, i) => {
          const Icon = lucideByName(icon.value);
          const picked = selected === icon.tag;
          return (
            <React.Fragment key={icon.tag}>
              {!q && icon.group && icon.group !== shown[i - 1]?.group && (
                <div className="col-span-full px-1 pt-1 text-[11px] text-muted-foreground">
                  {titles[icon.group] ?? humanizeType(icon.group)}
                </div>
              )}
              <button
                type="button"
                role="option"
                aria-selected={picked}
                aria-label={icon.name}
                title={icon.name}
                onClick={() => onChange(picked ? null : icon.value)}
                className={cell(picked)}
              >
                <Icon className="h-4 w-4" />
              </button>
            </React.Fragment>
          );
        })}
      </div>
    </div>
  );
};

/** The curated emoji grid — the "Emoji" tab, reusable on its own. */
export const EmojiGrid: React.FC<GridProps> = ({ value, onChange }) => {
  const { t } = useLingui();
  return (
    <div role="listbox" aria-label={t`Emoji`} className="grid max-h-40 grid-cols-8 gap-1 overflow-y-auto">
      {ICON_PICKER_EMOJI.map((emoji) => (
        <button
          key={emoji}
          type="button"
          role="option"
          aria-selected={value === emoji}
          aria-label={emoji}
          title={emoji}
          onClick={() => onChange(value === emoji ? null : emoji)}
          className={cn(cell(value === emoji), 'text-base leading-none')}
        >
          {emoji}
        </button>
      ))}
    </div>
  );
};

export const IconPicker: React.FC<IconPickerProps> = ({ value, onChange, action, className }) => (
  <Tabs defaultValue="lucide" className={className}>
    <TabsList className="h-7">
      <TabsTrigger value="lucide" className="h-6 px-2 text-xs">
        <Trans>Icons</Trans>
      </TabsTrigger>
      <TabsTrigger value="emoji" className="h-6 px-2 text-xs">
        <Trans>Emoji</Trans>
      </TabsTrigger>
    </TabsList>
    <TabsContent value="lucide" className="mt-2">
      <IconGrid value={value} onChange={onChange} action={action} />
    </TabsContent>
    <TabsContent value="emoji" className="mt-2">
      <EmojiGrid value={value} onChange={onChange} />
    </TabsContent>
  </Tabs>
);
