/**
 * The navigator's gutter follows the pointer in both directions of text: in a
 * right-to-left layout the panel sits on the right, so dragging its gutter left
 * makes it wider.
 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { NavigatorPanel } from '@src/components/navigator-panel/NavigatorPanel';

const descriptor = { id: 'probe', roots: [], header: { title: 'Chats' } } as never;

beforeEach(() => window.localStorage.clear());
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

function dragGutter(by: number): { before: number; after: number } {
  render(<NavigatorPanel descriptor={descriptor} />, { wrapper: MemoryRouter });
  const panel = screen.getByTestId('navigator-panel-probe');
  const before = parseFloat(panel.style.width);
  fireEvent.mouseDown(screen.getByTestId('navigator-resize-probe'), { clientX: 500 });
  fireEvent.mouseMove(window, { clientX: 500 + by });
  fireEvent.mouseUp(window);
  return { before, after: parseFloat(panel.style.width) };
}

describe('NavigatorPanel — gutter drag', () => {
  it('left-to-right: dragging right widens the panel', () => {
    const { before, after } = dragGutter(40);
    expect(after).toBe(before + 40);
  });

  it('right-to-left: dragging left widens the panel', () => {
    // The test DOM does not pass `direction` down from the page to the gutter; a browser does.
    vi.spyOn(window, 'getComputedStyle').mockReturnValue({ direction: 'rtl' } as CSSStyleDeclaration);
    const { before, after } = dragGutter(-40);
    expect(after).toBe(before + 40);
  });
});
