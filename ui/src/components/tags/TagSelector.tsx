import { useCallback, useMemo, useState, type ReactNode } from 'react';
import { useLingui } from '@lingui/react/macro';
import { useQuery } from '@tanstack/react-query';
import { Check } from 'lucide-react';
import apiClient from '@sdk/client';
import { matchesQuickSearch, quickSearchTerms } from '@src/components/asset-counters/quick-search';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { Popover, PopoverAnchor, PopoverContent } from '@src/components/ui/popover';
import { TagTreeList, treeRows } from './MessageTags';
import { TagInput } from './TagInput';
import { blockArea, reachedFrom } from './block-index';
import { useBlocks } from './use-blocks';

/** A menu at `anchor`, open for as long as it is rendered. */
function MenuAt({
  anchor,
  onClose,
  onOpenAutoFocus,
  testId,
  children,
}: {
  anchor: HTMLElement;
  onClose: () => void;
  onOpenAutoFocus?: (e: Event) => void;
  testId: string;
  children: ReactNode;
}) {
  return (
    <Popover open onOpenChange={(open) => !open && onClose()}>
      <PopoverAnchor virtualRef={{ current: anchor }} />
      <PopoverContent
        onOpenAutoFocus={onOpenAutoFocus}
        // A press on the anchor itself is the anchor's to handle: it closes the menu.
        onInteractOutside={(e) => anchor.contains(e.target as Node) && e.preventDefault()}
        align="start"
        className="w-72 p-3"
        data-testid={testId}
      >
        {children}
      </PopoverContent>
    </Popover>
  );
}

/**
 * The tag tree as a menu at `anchor`, for a thing that has ONE tag: the Stream Inbox's tree and add field, over
 * every tag in use, where a click picks. Rendered while open.
 */
export function TagSelector({
  anchor,
  tag,
  onPick,
  onClose,
}: {
  anchor: HTMLElement;
  tag: string;
  onPick: (tag: string) => void;
  onClose: () => void;
}) {
  return (
    <MenuAt
      anchor={anchor}
      onClose={onClose}
      // The tree is the menu: opening must not focus the add field, whose suggestions would cover it.
      onOpenAutoFocus={(e) => e.preventDefault()}
      testId="tag-selector"
    >
      <TagMenu
        tag={tag}
        onPick={(name) => {
          onClose();
          if (name !== tag) onPick(name);
        }}
      />
    </MenuAt>
  );
}

/** The project's blocks as a menu at `anchor`, to pick one that the block `tag` depends on. The field only finds. */
export function BlockSelector({
  project,
  anchor,
  tag,
  chosen,
  onPick,
  onClose,
}: {
  project?: string | null;
  anchor: HTMLElement;
  tag: string;
  /** What it already depends on. */
  chosen: string[];
  onPick: (tag: string) => void;
  onClose: () => void;
}) {
  const { t } = useLingui();
  const { data: index } = useBlocks({ project, follow: false }); // the document it is opened in follows them
  const [find, setFind] = useState('');
  const uses = useMemo(() => reachedFrom(index, tag), [index, tag]);
  const names = useMemo(() => [...(index?.blocks.keys() ?? [])].filter((name) => name !== tag), [index, tag]);
  const rows = useMemo(() => {
    const terms = quickSearchTerms(find);
    return treeRows(names.filter((name) => matchesQuickSearch(name, terms)), '');
  }, [names, find]);
  const open = (name: string) => !!index?.blocks.has(name) && name !== tag && !uses.has(name) && !chosen.includes(name);
  const pick = (name: string) => {
    onClose();
    onPick(name);
  };
  // It opens at the blocks beside this one, once: a later read must not move it under the hand.
  const ready = !!index;
  const openNear = useCallback(
    (list: HTMLElement | null) => {
      const near = list?.querySelector(`[data-testid="block-selector-option-${blockArea(tag)}"]`)?.closest('li');
      const scroller = list?.querySelector('ul');
      if (ready && near && scroller) scroller.scrollTop = near.offsetTop - scroller.offsetTop; // the menu is still growing: no rects
    },
    [ready, tag],
  );
  return (
    <MenuAt anchor={anchor} onClose={onClose} testId="block-selector">
      <input
        value={find}
        onChange={(e) => setFind(e.target.value)}
        onKeyDown={(e) => {
          if (e.key !== 'Enter' || !find.trim()) return;
          const first = rows.find((row) => open(row.name));
          if (first) pick(first.name);
        }}
        placeholder={t`Link statements…`}
        aria-label={t`Find statements`}
        className="h-6 w-full rounded border-none bg-transparent px-1 text-xs outline-none placeholder:text-muted-foreground"
        data-testid="block-selector-find"
      />
      <div ref={openNear}>
        {index && !rows.length && (
          <p className="mt-2 px-1 text-xs text-muted-foreground">{names.length ? t`No matching statements` : t`This project has no other statements`}</p>
        )}
        <TagTreeList
          className="mt-2 max-h-64 overflow-auto"
          rows={rows}
          muted={(name) => !index?.blocks.has(name)}
          off={(name) => (uses.has(name) ? 'faded' : !open(name) && 'plain')}
          iconOf={(name) => iconForType(index?.blocks.has(name) ? 'statement_doc' : 'tag')}
          trailing={(name) =>
            uses.has(name) ? (
              <span className="ms-auto text-xs text-muted-foreground">{t`uses this`}</span>
            ) : chosen.includes(name) ? (
              <Check className="ms-auto size-3.5" aria-label={t`Already added`} />
            ) : null
          }
          selected={null}
          onSelect={pick}
          rowTestId={(name) => `block-selector-option-${name}`}
        />
      </div>
    </MenuAt>
  );
}

function TagMenu({ tag, onPick }: { tag: string; onPick: (tag: string) => void }) {
  const { data } = useQuery({
    queryKey: ['tags', 'names'],
    queryFn: async () => (await apiClient.get<{ names?: string[] }>('/api/v1/tags/names'))?.names ?? [],
    retry: false,
  });
  // The current tag shows even before its doc is indexed.
  const known = useMemo(() => new Set([...(data ?? []), tag]), [data, tag]);
  const names = useMemo(() => [...known], [known]);
  const rows = useMemo(() => treeRows(names, ''), [names]);
  return (
    <>
      <TagInput tags={[tag]} hideTags suggestions={names} onAdd={onPick} onRemove={() => undefined} />
      <TagTreeList
        className="mt-2 max-h-64 overflow-auto"
        rows={rows}
        muted={(name) => !known.has(name)}
        selected={tag}
        revealSelected
        onSelect={onPick}
        rowTestId={(name) => `tag-selector-option-${name}`}
      />
    </>
  );
}
