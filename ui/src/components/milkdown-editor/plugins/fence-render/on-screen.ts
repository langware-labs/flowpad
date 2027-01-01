/** Holding and pointing at one block while the document around it is still drawing. */

/** The element that scrolls an open document: Milkdown's own, inside the editor's box. It is made after the box. */
export const docScroller = (box: HTMLElement): HTMLElement => box.querySelector<HTMLElement>('.milkdown') ?? box;

const ACTIONS = ['wheel', 'keydown', 'pointerdown', 'touchstart'] as const;

/** Call `then` once, at the person's next action. Returns how to stop waiting for it. */
export function onNextAction(then: () => void): () => void {
  const stop = () => ACTIONS.forEach((type) => window.removeEventListener(type, act, true));
  const act = () => {
    stop();
    then();
  };
  ACTIONS.forEach((type) => window.addEventListener(type, act, true));
  return stop;
}

let unpin: (() => void) | null = null;

/**
 * Keep `target` at `top` on screen while the document settles — a block is drawn, and fills in, after the text
 * around it, which would otherwise cut the scroll short — until the person does anything else.
 */
export function pinOnScreen(scroller: Element, target: HTMLElement, top: number, editor: Element): void {
  unpin?.();
  const align = () => {
    if (target.isConnected) scroller.scrollBy(0, target.getBoundingClientRect().top - top);
  };
  align();
  const observer = new ResizeObserver(align);
  observer.observe(editor);
  const release = () => {
    observer.disconnect();
    stop();
    unpin = null;
  };
  const stop = onNextAction(release);
  unpin = release;
}

/** Light `el` for a moment. */
export function flash(el: HTMLElement): void {
  el.classList.remove('flowpad-comment-flash');
  void el.offsetWidth;
  el.classList.add('flowpad-comment-flash');
}
