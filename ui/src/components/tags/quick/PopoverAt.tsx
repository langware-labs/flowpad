import { useEffect, useState, type ComponentProps } from 'react';
import { Popover, PopoverAnchor, PopoverContent } from '@src/components/ui/popover';

/** A menu at an element that is not React's (a card in a document), open for as long as it is rendered. */
export function PopoverAt({
  anchor,
  onClose,
  children,
  ...content
}: { anchor: HTMLElement; onClose: () => void } & ComponentProps<typeof PopoverContent>) {
  // The card can be drawn again under an open menu: it stays where the anchor was.
  const [at] = useState(() => {
    let last = anchor.getBoundingClientRect();
    return {
      getBoundingClientRect: () => (anchor.isConnected ? (last = anchor.getBoundingClientRect()) : last),
    };
  });
  useEffect(() => {
    anchor.dataset.state = 'open';
    return () => void delete anchor.dataset.state;
  }, [anchor]);
  return (
    <Popover open onOpenChange={(open) => !open && onClose()}>
      <PopoverAnchor virtualRef={{ current: at }} />
      <PopoverContent
        align="start"
        className="w-72 p-3"
        // A press on the anchor itself is the anchor's to handle: it closes the menu.
        onInteractOutside={(e) => anchor.contains(e.target as Node) && e.preventDefault()}
        {...content}
      >
        {children}
      </PopoverContent>
    </Popover>
  );
}
