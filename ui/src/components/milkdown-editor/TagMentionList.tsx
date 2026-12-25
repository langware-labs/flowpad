import { useEffect, useMemo } from 'react';
import type { EditorView } from '@milkdown/prose/view';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { useTagNames } from '@src/components/tags/use-tag-names';
import { Command, CommandItem, CommandList } from '@src/components/ui/command';
import { Popover, PopoverAnchor, PopoverContent } from '@src/components/ui/popover';
import { closeTagList, pickTag, selectTag, setTagNames, type TagOffer } from './plugins/tag-mentions';

/**
 * Tells the document which names are tags, for as long as it is rendered, and shows the ones `offer`ed for what is
 * being typed. The focus stays in the document: its keys move through the list (`plugins/tag-mentions.ts`).
 */
export function TagMentionList({ view, offer, onPick }: { view: EditorView; offer: TagOffer | null; onPick: () => void }) {
  const names = useTagNames();
  useEffect(() => {
    if (!view.isDestroyed) setTagNames(view, names);
  }, [view, names]);

  const from = offer?.from;
  const anchor = useMemo(() => {
    const getBoundingClientRect = () => {
      const { left, top, bottom } = view.coordsAtPos(Math.min(from ?? 0, view.state.doc.content.size));
      return new DOMRect(left, top, 0, bottom - top);
    };
    return { current: { getBoundingClientRect, contextElement: view.dom } }; // it follows what scrolls the document
  }, [view, from]);
  if (!offer) return null;

  const TagIcon = iconForType('tag');
  const stay = (e: Event) => e.preventDefault();
  return (
    <Popover open onOpenChange={(open) => !open && closeTagList(view)}>
      <PopoverAnchor virtualRef={anchor} />
      <PopoverContent
        align="start"
        onOpenAutoFocus={stay}
        onCloseAutoFocus={stay}
        onFocusOutside={stay}
        className="w-auto min-w-[160px] max-w-[calc(100vw-1rem)] p-1"
        data-testid="tag-mention-list"
      >
        <Command
          shouldFilter={false}
          value={offer.names[offer.selected]}
          onValueChange={(name) => selectTag(view, offer.names.indexOf(name))}
          className="h-auto bg-transparent"
        >
          <CommandList className="max-h-48">
            {offer.names.map((name) => (
              <CommandItem
                key={name}
                value={name}
                onMouseDown={(e) => e.preventDefault()}
                onSelect={() => {
                  onPick();
                  pickTag(view, name);
                }}
                className="text-xs"
                data-testid={`tag-mention-option-${name}`}
              >
                <TagIcon className="!size-3 text-muted-foreground" />
                {name}
              </CommandItem>
            ))}
          </CommandList>
        </Command>
      </PopoverContent>
    </Popover>
  );
}
