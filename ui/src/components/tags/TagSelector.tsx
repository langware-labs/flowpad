import { useMemo } from 'react';
import { useQuery } from '@tanstack/react-query';
import apiClient from '@sdk/client';
import { Popover, PopoverAnchor, PopoverContent } from '@src/components/ui/popover';
import { TagTreeList, treeRows } from './MessageTags';
import { TagInput } from './TagInput';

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
    <Popover open onOpenChange={(open) => !open && onClose()}>
      <PopoverAnchor virtualRef={{ current: anchor }} />
      <PopoverContent
        // The tree is the menu: opening must not focus the add field, whose suggestions would cover it.
        onOpenAutoFocus={(e) => e.preventDefault()}
        // A press on the chip itself is the chip's to handle: it closes the menu.
        onInteractOutside={(e) => anchor.contains(e.target as Node) && e.preventDefault()}
        align="start"
        className="w-72 p-3"
        data-testid="tag-selector"
      >
        <TagMenu
          tag={tag}
          onPick={(name) => {
            onClose();
            if (name !== tag) onPick(name);
          }}
        />
      </PopoverContent>
    </Popover>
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
