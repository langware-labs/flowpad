// A framed /win view (forkit's terminal) runs a tab of its own page; a /dock view or a /win popout keeps the shared Tab.
import { renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it } from 'vitest';
import { DockPointer } from '@src/navigation/DockPointer';
import { isEmbeddedView, resetEmbeddedTabForTests, setEmbeddedTab } from '@src/tabs/embedded-tab';
import { useTerminalTabs } from '@src/tabs/use-tab-manager';

const FORK = 'agentic_process-0b4f6a39-2b1e-4c7a-9d0e-5f3a1c2b4d6e';
const realTop = Object.getOwnPropertyDescriptor(window, 'top');

function framed(isFramed: boolean): void {
  Object.defineProperty(window, 'top', { configurable: true, get: () => (isFramed ? ({} as Window) : window) });
}

afterEach(() => {
  resetEmbeddedTabForTests();
  if (realTop) Object.defineProperty(window, 'top', realTop);
});

describe('a framed /win view saves no tab', () => {
  it('only a framed /win view is embedded', () => {
    framed(true);
    expect(isEmbeddedView(DockPointer.fromUrl(`/win/shell/${FORK}`))).toBe(true);
    expect(isEmbeddedView(DockPointer.fromUrl(`/dock/shell/${FORK}`))).toBe(false);
    framed(false);
    expect(isEmbeddedView(DockPointer.fromUrl(`/win/shell/${FORK}`))).toBe(false);
  });

  it('runs exactly its own tab, keyed like the URL', () => {
    const dock = DockPointer.fromUrl(`/win/shell/${FORK}`);
    setEmbeddedTab(dock);
    const { result } = renderHook(() => useTerminalTabs('all'));
    expect(result.current).toHaveLength(1);
    expect(result.current[0].getKey()).toBe(dock.tabHash);
    expect(`${result.current[0].target_type}-${result.current[0].target_id}`).toBe(FORK);
  });
});
