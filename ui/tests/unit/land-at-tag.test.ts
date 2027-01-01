/** A link to a tag (`?at=<tag>`) opens the document at that tag's block, once. */
import { renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { useLandAtTag } from '@src/components/milkdown-editor/use-land-at-tag';

const scrolls: number[] = [];

/** An editor's box; Milkdown's own scroller is inside it, its blocks 300px apart. */
function editorBox(...tags: string[]): HTMLElement {
  const box = document.body.appendChild(document.createElement('div'));
  const scroller = box.appendChild(Object.assign(document.createElement('div'), { className: 'milkdown' }));
  scroller.scrollBy = ((_x: number, y: number) => void scrolls.push(y)) as typeof scroller.scrollBy;
  tags.forEach((tag) => draw(box, tag));
  return box;
}
function draw(box: HTMLElement, tag: string) {
  const scroller = box.firstElementChild!;
  const block = document.createElement('div');
  const top = (scroller.children.length + 1) * 300;
  block.dataset.blockTag = tag;
  block.getBoundingClientRect = () => ({ top }) as DOMRect;
  scroller.appendChild(block);
}
const lit = (el: HTMLElement) =>
  [...el.querySelectorAll<HTMLElement>('.flowpad-comment-flash')].map((b) => b.dataset.blockTag);
const observed = () => new Promise((r) => setTimeout(r));

afterEach(() => {
  scrolls.length = 0;
  document.body.replaceChildren();
});

describe('useLandAtTag', () => {
  it('goes to the first block at the tag or under it, with room for the heading above', () => {
    const el = editorBox('spec.shapes', 'spec.shape.kinds', 'spec.shape');
    const done = vi.fn();
    renderHook(() => useLandAtTag(el, 'spec.shape', done));
    expect(lit(el)).toEqual(['spec.shape.kinds']);
    expect(scrolls).toEqual([600 - 64]);
    expect(done).toHaveBeenCalledTimes(1);
  });

  it('waits for a block that is drawn after the text', async () => {
    const el = editorBox();
    const done = vi.fn();
    renderHook(() => useLandAtTag(el, 'spec', done));
    expect(done).not.toHaveBeenCalled();
    draw(el, 'spec');
    await observed();
    expect(lit(el)).toEqual(['spec']);
    expect(done).toHaveBeenCalledTimes(1);
  });

  it('gives up when the person scrolls first: a block drawn later never pulls them away', async () => {
    const el = editorBox();
    const done = vi.fn();
    renderHook(() => useLandAtTag(el, 'spec', done));
    window.dispatchEvent(new Event('wheel'));
    draw(el, 'spec');
    await observed();
    expect(scrolls).toEqual([]);
    expect(done).toHaveBeenCalledTimes(1);
  });
});
