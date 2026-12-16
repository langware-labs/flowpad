import { AgenticProcess, DockPointerData, ViewType } from '@sdk';
import { ViewMode } from '@src/contexts/view-mode-context';
import { NavigationActions } from '@src/navigation/NavigationActions';
import { afterEach, describe, expect, it, vi } from 'vitest';

// Regression suite for C03: Quick Create (Standard view) starts the process but
// the browser stays on Home because openShellProcess crashed with
// "Cannot read properties of undefined (reading 'viewMode')" whenever it was
// called without navigation options.
describe('NavigationActions.openShellProcess', () => {
  afterEach(() => {
    NavigationActions.resetPendingNavigationForTests();
    vi.restoreAllMocks();
  });

  function setup() {
    window.history.pushState({}, '', '/');
    const terminalDockPointer = new DockPointerData(ViewType.SHELL, 'agentic_process-codex-process-123');
    const process = {
      id: 'codex-process-123',
      worker_type: 'codex',
      terminalDockPointer,
    };
    vi.spyOn(AgenticProcess, 'getByIdFromCache').mockReturnValue(process as AgenticProcess);
    const navigation = new NavigationActions(vi.fn(), null);
    const openDockSpy = vi.spyOn(navigation, 'openDock').mockImplementation(() => undefined);
    return { process, terminalDockPointer, navigation, openDockSpy };
  }

  it('opens a cached Codex process from Standard Home when no view-mode options are provided', async () => {
    const { process, terminalDockPointer, navigation, openDockSpy } = setup();

    await expect(navigation.openShellProcess(process.id)).resolves.toBe(process);
    expect(openDockSpy).toHaveBeenCalledTimes(1);
    expect(openDockSpy.mock.calls[0][0]).toBe(terminalDockPointer);
  });

  it('opens the terminal dock when options are an explicit empty object', async () => {
    const { process, terminalDockPointer, navigation, openDockSpy } = setup();

    await expect(navigation.openShellProcess(process.id, {})).resolves.toBe(process);
    expect(openDockSpy).toHaveBeenCalledTimes(1);
    expect(openDockSpy.mock.calls[0][0]).toBe(terminalDockPointer);
  });

  it('opens the terminal dock when every option value is nullish (stringified record is empty)', async () => {
    const { process, terminalDockPointer, navigation, openDockSpy } = setup();

    await expect(navigation.openShellProcess(process.id, { viewMode: undefined as unknown as string })).resolves.toBe(
      process,
    );
    expect(openDockSpy).toHaveBeenCalledTimes(1);
    expect(openDockSpy.mock.calls[0][0]).toBe(terminalDockPointer);
  });

  it('viewMode=vibe opens the SAME shell dock, with the mode riding as an option', async () => {
    // One tab per process: vibe is a rendering mode of the shell dock, never a
    // second URL family/tab identity (the old Display surface is retired).
    const { process, terminalDockPointer, navigation, openDockSpy } = setup();

    await expect(navigation.openShellProcess(process.id, { viewMode: 'vibe' })).resolves.toBe(process);
    expect(openDockSpy).toHaveBeenCalledTimes(1);
    const [dock, extraOptions] = openDockSpy.mock.calls[0];
    expect(dock).toBe(terminalDockPointer);
    expect(extraOptions).toEqual({ viewMode: 'vibe' });
  });
});

// Entering or leaving Vibe rearranges the whole screen, so that switch (and only
// that one) asks the router for a view transition — the two screens cross-fade.
describe('NavigationActions.switchSessionSurface', () => {
  afterEach(() => {
    NavigationActions.resetPendingNavigationForTests();
    delete (document as { startViewTransition?: unknown }).startViewTransition;
  });

  function switchFrom(from: string, to: ViewMode) {
    (document as { startViewTransition?: unknown }).startViewTransition = vi.fn();
    window.history.pushState({}, '', `/dock/shell/agentic_process-p1?viewMode=${from}`);
    const navigate = vi.fn();
    new NavigationActions(navigate, null).switchSessionSurface('p1', to);
    expect(navigate).toHaveBeenCalledTimes(1);
    return navigate.mock.calls[0][1];
  }

  it('animates a switch into Vibe and out of it', () => {
    expect(switchFrom('advanced', ViewMode.Vibe)).toMatchObject({ viewTransition: true });
    NavigationActions.resetPendingNavigationForTests();
    expect(switchFrom('vibe', ViewMode.Standard)).toMatchObject({ viewTransition: true });
  });

  it('keeps Chat ⇄ Terminal instant', () => {
    expect(switchFrom('advanced', ViewMode.Standard)).not.toHaveProperty('viewTransition');
  });
});
