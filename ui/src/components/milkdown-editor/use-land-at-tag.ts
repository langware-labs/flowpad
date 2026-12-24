import { useEffect, useRef } from 'react';
import { tagIsWithin } from '@sdk/tags/grammar';
import { docScroller, flash, onNextAction, pinOnScreen } from './plugins/fence-render/on-screen';

/** Room above the block, so the heading it stands under is on screen with it. */
const ROOM_ABOVE = 64;

/**
 * Open a document at a tag: scroll to its first block tagged `tag`, or under it, and light it. Blocks are drawn after
 * the text, so this waits for the block — unless the person scrolls, types or clicks first. `onDone` runs once either
 * way: the link is used.
 */
export function useLandAtTag(box: HTMLElement | null, tag: string | undefined, onDone?: () => void) {
  const done = useRef(onDone);
  done.current = onDone;

  useEffect(() => {
    if (!box || !tag) return;
    const land = () => {
      const blocks = Array.from(box.querySelectorAll<HTMLElement>('[data-block-tag]'));
      const block = blocks.find((el) => tagIsWithin(el.dataset.blockTag ?? '', tag));
      if (!block) return;
      stop();
      const scroller = docScroller(box);
      const top = scroller.getBoundingClientRect().top + ROOM_ABOVE;
      pinOnScreen(scroller, block, top, block.parentElement ?? scroller);
      flash(block);
      done.current?.();
    };
    const drawn = new MutationObserver(land);
    const stopWaiting = onNextAction(() => {
      drawn.disconnect();
      done.current?.();
    });
    const stop = () => {
      drawn.disconnect();
      stopWaiting();
    };
    drawn.observe(box, { subtree: true, childList: true, attributes: true, attributeFilter: ['data-block-tag'] });
    land();
    return stop;
  }, [box, tag]);
}
