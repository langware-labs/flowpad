/** A markdown tab that is left and reopened comes back at the offset it was scrolled to. */
import { renderHook } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { useRememberedScroll } from '@src/components/milkdown-editor/MilkdownEditor';

function scroller(height: number): HTMLDivElement {
  const el = document.createElement('div');
  el.appendChild(document.createElement('div'));
  Object.defineProperty(el, 'scrollHeight', { value: height, configurable: true });
  Object.defineProperty(el, 'clientHeight', { value: 100, configurable: true });
  return el;
}

// flowpad:capsule tag
// version: 1
// data:
//   tags:
//     breadcrumb.test.markdown_tab_scroll.rules: FAILING? read this tag's rules before
//       touching useRememberedScroll in MilkdownEditor.tsx
// flowpad:endcapsule tag
describe('useRememberedScroll', () => {
  it('puts back the offset the document was left at', () => {
    const first = scroller(2000);
    const run1 = renderHook(() => useRememberedScroll(first, 'doc-a'));
    first.scrollTop = 640;
    first.dispatchEvent(new Event('scroll'));
    run1.unmount();

    const second = scroller(2000);
    renderHook(() => useRememberedScroll(second, 'doc-a'));
    expect(second.scrollTop).toBe(640);
  });

  it('puts it back on the element that scrolls: Milkdown makes its own, inside the box, after the box', async () => {
    const left = document.createElement('div');
    left.appendChild(Object.assign(scroller(2000), { className: 'milkdown' }));
    const run1 = renderHook(() => useRememberedScroll(left, 'doc-c'));
    const inner = left.firstElementChild as HTMLElement;
    inner.scrollTop = 640;
    inner.dispatchEvent(new Event('scroll')); // does not bubble, as in a browser
    run1.unmount();

    const box = document.createElement('div');
    renderHook(() => useRememberedScroll(box, 'doc-c'));
    const late = box.appendChild(Object.assign(scroller(2000), { className: 'milkdown' }));
    const drawn = () => new Promise((r) => setTimeout(r));
    await drawn();
    expect(late.scrollTop).toBe(640);

    // A block above is drawn and moves the text: held, until the person scrolls.
    late.scrollTop = 980;
    late.appendChild(document.createElement('div'));
    await drawn();
    expect(late.scrollTop).toBe(640);
    window.dispatchEvent(new Event('wheel'));
    late.scrollTop = 980;
    late.appendChild(document.createElement('div'));
    await drawn();
    expect(late.scrollTop).toBe(980);
  });

  it('keeps documents apart', () => {
    const other = scroller(2000);
    renderHook(() => useRememberedScroll(other, 'doc-b'));
    expect(other.scrollTop).toBe(0);
  });

  it('puts nothing back when the visit opens at a block instead', () => {
    const el = scroller(2000);
    renderHook(() => useRememberedScroll(el, 'doc-a', true));
    expect(el.scrollTop).toBe(0);
  });
});
