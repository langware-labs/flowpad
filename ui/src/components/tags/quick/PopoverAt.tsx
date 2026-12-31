import { useEffect, useState, type ComponentProps } from 'react';
import { Popover, PopoverAnchor, PopoverContent } from '@src/components/ui/popover';

/** An element that is not React's (a card in a document), or a place in its text. */
export type PopoverPlace = HTMLElement | { getBoundingClientRect: () => DOMRect; contextElement: Element };

/** A menu at `anchor`, open for as long as it is rendered. */
export function PopoverAt({
  anchor,
  onClose,
  children,
  ...content
}: { anchor: PopoverPlace; onClose: () => void } & ComponentProps<typeof PopoverContent>) {
  const element = anchor instanceof HTMLElement ? anchor : null;
  // The card can be drawn again under an open menu: it stays where the anchor was.
  const [held] = useState(() => {
    if (!element) return null;
    let last = element.getBoundingClientRect();
    return {
      getBoundingClientRect: () => (element.isConnected ? (last = element.getBoundingClientRect()) : last),
    };
  });
  useEffect(() => {
    if (!element) return;
    element.dataset.state = 'open';
    return () => void delete element.dataset.state;
  }, [element]);
  return (
    <Popover open onOpenChange={(open) => !open && onClose()}>
      <PopoverAnchor virtualRef={{ current: held ?? anchor }} />
      <PopoverContent
        // A press on the anchor itself is the anchor's to handle: it closes the menu.
        onInteractOutside={(e) => element?.contains(e.target as Node) && e.preventDefault()}
        {...content}
      >
        {children}
      </PopoverContent>
    </Popover>
  );
}
