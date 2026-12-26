import { useCallback, useMemo, useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import { Check } from 'lucide-react';
import { matchesQuickSearch, quickSearchTerms } from '@src/components/asset-counters/quick-search';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { TagTreeList, treeRows } from './MessageTags';
import { blockArea, reachedFrom } from './block-index';
import { PopoverAt } from './quick/PopoverAt';
import { useBlocks } from './use-blocks';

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
    return treeRows(
      names.filter((name) => matchesQuickSearch(name, terms)),
      '',
    );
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
    <PopoverAt anchor={anchor} onClose={onClose} data-testid="block-selector">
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
          <p className="mt-2 px-1 text-xs text-muted-foreground">
            {names.length ? t`No matching statements` : t`This project has no other statements`}
          </p>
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
    </PopoverAt>
  );
}
