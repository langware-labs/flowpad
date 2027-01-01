/**
 * Dragging a chip past a neighbour reorders the strip, and "past" follows the
 * reading direction.
 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { TabStrip, type TabStripItem } from '@src/components/tabs/TabStrip';

const locale = vi.hoisted(() => ({ dir: 'ltr' as 'ltr' | 'rtl' }));
vi.mock('@src/contexts/locale-context', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@src/contexts/locale-context')>()),
  useLocaleInfo: () => ({ dir: locale.dir }),
}));

afterEach(() => {
  cleanup();
  locale.dir = 'ltr';
});

describe('TabStrip drag-reorder follows the reading direction', () => {
  const THREE: TabStripItem[] = ['a', 'b', 'c'].map((key) => ({ key, title: key, testId: `chip-${key}` }));

  // Lays the three 40px chips out in reading order and drags `a` from one x to another.
  function dragA(dir: 'ltr' | 'rtl', span?: [number, number]) {
    locale.dir = dir;
    const onReorderCommit = vi.fn();
    const onSelect = vi.fn();
    render(
      <TabStrip
        items={THREE}
        activeKey="c"
        onSelect={onSelect}
        onClose={() => {}}
        onReorderPreview={() => {}}
        onReorderCommit={onReorderCommit}
      />,
    );
    THREE.forEach(({ key }, i) => {
      const left = dir === 'rtl' ? 80 - i * 40 : i * 40;
      screen.getByTestId(`chip-${key}`).getBoundingClientRect = () => ({ left, width: 40 }) as DOMRect;
    });
    const [from, to] = span ?? (dir === 'rtl' ? [100, 50] : [20, 70]);
    // jsdom has no PointerEvent, so fireEvent.pointer* drops clientX.
    const pointer = (type: string, clientX: number) => new MouseEvent(type, { clientX, bubbles: true });
    fireEvent(screen.getByTestId('chip-a'), pointer('pointerdown', from));
    fireEvent(window, pointer('pointermove', to));
    fireEvent(window, pointer('pointerup', to));
    fireEvent.click(screen.getByTestId('chip-a'));
    return { onReorderCommit, onSelect };
  }

  it('LTR: dragging right past a chip drops after it', () => {
    expect(dragA('ltr').onReorderCommit).toHaveBeenCalledWith('a', 'b', 'c');
  });

  it('RTL: dragging left past a chip drops after it', () => {
    expect(dragA('rtl').onReorderCommit).toHaveBeenCalledWith('a', 'b', 'c');
  });

  it('a drag that moved the chip does not select it', () => {
    expect(dragA('ltr').onSelect).not.toHaveBeenCalled();
  });

  it('a click whose pointer drifted past the drag threshold still selects the chip', () => {
    expect(dragA('ltr', [10, 18]).onSelect).toHaveBeenCalledWith('a');
  });
});
