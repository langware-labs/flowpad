/**
 * The inert stand-in for `@src/navigation/useDockNavigation`, for tests that only need the hook
 * to exist: nothing is open, and every navigation call is a spy that does nothing.
 *
 * `vi.mock` is hoisted per file, so each test keeps its own line:
 *   vi.mock('@src/navigation/useDockNavigation', async () => (await import('../utils/dock-nav-mocks')).inert);
 *
 * A test that asserts on navigation, needs a current dock, or must prove a component never
 * navigates (every method exists here) writes its own mock.
 */
import { vi } from 'vitest';

const navigation = {
  closeDock: vi.fn(),
  openDiscover: vi.fn(),
  openDiscoverAsset: vi.fn(),
  openDock: vi.fn(),
  openDockOnThisPage: vi.fn(),
  openLens: vi.fn(),
  openNewShell: vi.fn(),
  openPage: vi.fn(),
  openShellProcess: vi.fn(),
  openTab: vi.fn(),
};

export const inert = {
  useDockNavigation: () => ({ navigation, currentDock: null }),
  useCurrentDock: () => null,
  useIsHomeSurface: () => false,
};
