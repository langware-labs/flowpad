/**
 * Errors as a person meets them (`docs/errors.md`): the footer's mark and list, one card with its fix, Dismiss and
 * Details, and the same card from a chip anywhere. The real provider works them out; its data and what leaves the
 * window are stubbed.
 */
import { act, cleanup, render, screen, waitFor, within } from '@testing-library/react';
import { userEvent as events } from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  AgenticProcess,
  ContextEntitiesEnum,
  dataContext,
  NeedsYouMark,
  Project,
  type UserWarning,
  ViewType,
} from '@sdk';
import { fakeSource } from '../fake-source';

const h = vi.hoisted(() => ({
  install: 'installed',
  update: false,
  sources: [] as unknown[],
  setSetup: (_: { warning: UserWarning | null }) => {},
  runs: {} as Record<string, unknown[]>,
  signIn: { start: vi.fn(), cancel: vi.fn(), granted: () => {} },
  openDock: vi.fn(),
  diagnosis: vi.fn(),
  diagnoseAndFix: vi.fn(async () => {}),
}));
vi.mock('@sdk/react/primary-content', async (orig) => ({
  ...(await orig<object>()),
  useAfterPrimaryContent: () => true,
}));
vi.mock('@sdk/react/hooks/useLazyAsset', () => {
  // One record per state, as the real hook returns its cached value: a new one every render would never settle.
  const records = new Map<string, unknown>();
  const status = () => {
    const key = `${h.install}/${h.update}`;
    if (!records.has(key))
      records.set(key, {
        harnesses: ['claude', 'codex', 'copilot', 'opencode'].map((w) => ({
          kind: `harness.${w}.cli`,
          install: h.install,
          ...(h.update && w === 'codex'
            ? {
                worker_type: w,
                label: 'Codex',
                version: '0.154.0',
                latest_version: '0.169.0',
                update: 'available',
                update_command: 'brew upgrade codex',
              }
            : {}),
        })),
      });
    return records.get(key);
  };
  return { useLazyAsset: (asset: string) => ({ data: asset === 'status' ? status() : null, isLoading: false }) };
});
vi.mock('@src/hooks/entity-hooks', () => {
  const none: unknown[] = [];
  return {
    useEntitiesQuery: (q: { name?: string }) => ({
      data: q.name === 'data-sources:list' ? h.sources : none,
      isSuccess: true,
    }),
  };
});
vi.mock('@src/hooks/automations/useAutomations', () => ({
  useAutomations: () => ({ data: undefined }),
  useRunOnce: () => ({ mutateAsync: vi.fn() }),
}));
vi.mock('@src/components/setup-incomplete/use-setup-incomplete-warning', async () => {
  const { create } = await import('zustand');
  const useSetup = create<{ warning: UserWarning | null }>(() => ({ warning: null }));
  h.setSetup = useSetup.setState;
  return { useSetupIncompleteWarning: () => useSetup((s) => s.warning) };
});
vi.mock('@src/components/entity-execution-panel/hooks/useProcessesForTarget', () => {
  const none: unknown[] = [];
  return { useProcessesForTarget: (target?: string) => ({ processes: (target && h.runs[target]) || none }) };
});
vi.mock('@src/hooks/use-flow-data-trace', () => ({ useFlowDataTrace: () => ({ events: [] }) }));
vi.mock('@src/components/oauth/use-provider-sign-in', () => ({
  useProviderSignIn: (_provider: string, { onGranted }: { onGranted: () => void }) => {
    h.signIn.granted = onGranted;
    return { connecting: false, signIn: h.signIn.start, cancel: h.signIn.cancel };
  },
}));
vi.mock('@src/navigation', () => ({
  useDockNavigation: () => ({ navigation: { openTab: vi.fn(), openDock: h.openDock } }),
}));
vi.mock('@src/notifications/diagnose/diagnose-and-fix', () => ({ diagnoseAndFix: h.diagnoseAndFix }));
vi.mock('@sdk', async (orig) => ({ ...(await orig<object>()), helpRequestDiagnosis: h.diagnosis }));

const { notify } = await import('@src/notifications/notify');
const { useAlertStore, useDiagnosisLinks } = await import('@src/notifications/alerts-store');
const { useErrorDetailsStore } = await import('@src/notifications/error-details-store');
const { useHarnessLoginStore } = await import('@src/components/harness-login/harness-login-store');
const { ErrorsProvider } = await import('@src/components/errors/ErrorsProvider');
const { SourceStatusLine } = await import('@src/components/data-sources/source-parts');
const { WarningsPopover } = await import('@src/components/warnings-popover/warnings-popover');
const { __resetCleanupStoreForTest, ingestCleanupSummary } = await import('@sdk/stores/project-cleanup-store');

const userEvent = events.setup({ delay: null, pointerEventsCheck: 0 });
const app = () => (
  <ErrorsProvider>
    <WarningsPopover />
    {(h.sources as ReturnType<typeof fakeSource>[]).map((source) => (
      <SourceStatusLine key={source.id} source={source} />
    ))}
  </ErrorsProvider>
);
const trigger = () => screen.findByTestId('warnings-popover-trigger');
/** The open list's line that says `text`, its card under it when it is open. */
const line = (text: string) =>
  within(screen.getByTestId('errors-list')).getAllByText(text)[0].closest<HTMLElement>('[data-testid="error-line"]')!;
const openLine = (text: string) => userEvent.click(within(line(text)).getAllByText(text)[0]);
async function openList() {
  const view = render(app());
  await userEvent.click(await trigger());
  return view;
}
const press = (el: HTMLElement, testId: string) => userEvent.click(within(el).getByTestId(testId));

beforeEach(() => {
  dataContext.bootstrapInfo = null;
  Object.assign(h, { install: 'installed', update: false, sources: [], runs: {} });
  h.setSetup({ warning: null });
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.clearAllMocks();
  useAlertStore.setState({ alerts: [] });
  useDiagnosisLinks.setState({ links: {} });
  useErrorDetailsStore.setState({ shown: null });
  useHarnessLoginStore.setState({ open: false });
  dataContext.bootstrapInfo = null;
  dataContext.setWarnings([]);
  __resetCleanupStoreForTest();
});

describe('a source that is signed out', () => {
  const need = { kind: 'connection', name: 'acme', title: 'Acme', state: 'refused', scopes: [] };
  const stopped = () =>
    fakeSource('Calendar', 'acme', { status: 'setup', health: 'config_error', setup_needs: [need] });

  it('has one card, from its chip and from the list; a sign-in waited for in one is waited for in the other', async () => {
    const source = stopped();
    h.sources = [source];
    source.verify = vi.fn(() => Promise.resolve({ ready: false, detail: 'still refused' })) as never;
    await openList();
    await openLine('Calendar');
    await press(line('Calendar'), 'error-fix');
    expect(h.signIn.start).toHaveBeenCalledOnce();
    expect(within(line('Calendar')).getByTestId('error-fix').textContent).toBe('Waiting for Acme…');

    // Closed and opened from its chip: the same wait, and it can be called off.
    await userEvent.click(screen.getByTestId('error-chip'));
    const card = () => screen.getByTestId('error-card');
    await waitFor(() => expect(screen.queryByTestId('errors-list')).toBeNull());
    expect(within(card()).getByTestId('error-fix').textContent).toBe('Waiting for Acme…');
    await press(card(), 'error-cancel');
    expect(h.signIn.cancel).toHaveBeenCalledOnce();
    expect(within(card()).getByTestId('error-fix').textContent).toBe('Reconnect');

    // Signed in is not fixed yet: the source says whether it reads.
    await press(card(), 'error-fix');
    act(() => h.signIn.granted());
    expect((await within(card()).findByTestId('error-said')).textContent).toBe(
      'Signed in, and still refused: still refused',
    );
  });

  it('a check that finds it still broken says so on the card, not in a toast', async () => {
    const source = fakeSource('News', 'acme', { health: 'config_error', error_code: 'odd' });
    source.verify = vi.fn(() => Promise.resolve({ ready: false, detail: '' })) as never;
    h.sources = [source];
    render(app());
    await userEvent.click(await screen.findByTestId('error-chip'));
    await userEvent.click(within(screen.getByTestId('error-card')).getByText('Try again'));
    expect((await screen.findByTestId('error-said')).textContent).toBe('Tried just now: still the same.');
    expect(useAlertStore.getState().alerts).toEqual([]);
  });

  it('Dismiss puts it off as it is now', async () => {
    const hide = vi.spyOn(NeedsYouMark, 'hide').mockResolvedValue();
    const source = stopped();
    h.sources = [source];
    render(app());
    await userEvent.click(await screen.findByTestId('error-chip'));
    await press(screen.getByTestId('error-card'), 'error-dismiss');
    expect(hide).toHaveBeenCalledWith(expect.stringMatching(/^user-.*\/error\/acme$/), 'signed_out');
  });
});

describe('what was logged', () => {
  it('opens its card, with Details over it, and Diagnose & fix starts with its words', async () => {
    notify.warning({ id: 'w', title: 'Slow query', message: 'took 9s' });
    notify.error({ id: 'e', title: 'Save failed', message: 'disk full' });
    await openList();
    expect(within(line('Save failed')).getByTestId('error-line-fix').textContent).toBe('Diagnose & fix');
    await openLine('Slow query');
    await press(line('Slow query'), 'error-details-open');
    expect(useErrorDetailsStore.getState().shown?.id).toBe('w');
    act(() => useErrorDetailsStore.getState().close());
    await press(line('Slow query'), 'error-fix');
    // Its key links it to the conversation, whose status the card then shows.
    expect(h.diagnoseAndFix).toHaveBeenCalledWith('Slow query\ntook 9s', 'warning', 'w');
    await userEvent.click(screen.getByTestId('errors-dismiss-all'));
    expect(useAlertStore.getState().alerts).toEqual([]);
  });

  it.each([
    [
      { diagnosis: { status: 'needs_action', summary: 'Your session expired.' } },
      'diagnosed',
      'Diagnosed: Your session expired.',
    ],
    [
      { diagnosis: { status: 'unrecognized', summary: 'Unclear.' }, reported: true, replied: true },
      'replied',
      'Help desk replied',
    ],
  ])('diagnosed, it says how that went, and opens its conversation', async (state, status, words) => {
    h.diagnosis.mockResolvedValue({
      diagnosing: false,
      reportable: false,
      reported: false,
      desk: '',
      pass_on: '',
      ...state,
    });
    notify.error({ id: 'e', title: 'Cloud Request Failed', message: '403' });
    useDiagnosisLinks.getState().link('e', 'conv-1');
    await openList();
    await openLine('Cloud Request Failed');
    const row = line('Cloud Request Failed');
    expect((await within(row).findByText(words)).closest('[data-status]')?.getAttribute('data-status')).toBe(status);
    expect(within(row).getByTestId<HTMLButtonElement>('error-fix').disabled).toBe(true);
    await press(row, 'error-dismiss');
    expect(useAlertStore.getState().alerts).toEqual([]);
  });

  it('Open conversation leaves the list', async () => {
    h.diagnosis.mockResolvedValue({ diagnosing: true });
    notify.error({ id: 'e', title: 'Cloud Request Failed', message: '403' });
    useDiagnosisLinks.getState().link('e', 'conv-1');
    await openList();
    await openLine('Cloud Request Failed');
    await press(line('Cloud Request Failed'), 'error-open-conversation');
    expect(String(h.openDock.mock.calls[0][0])).toContain('conv-1');
    await waitFor(() => expect(screen.queryByTestId('errors-list')).toBeNull());
  });
});

describe('what the app says of itself', () => {
  const stalled: UserWarning = {
    id: 'setup-incomplete',
    icon: '',
    color: 'yellow',
    message: 'Setup stalled',
    description: 'An install failed.',
    targetView: ViewType.HOME,
  };
  beforeEach(() => {
    dataContext.bootstrapInfo = { env: { env_name: 'desktop' } } as never;
  });

  it('a missing worker is fixed in the login window', async () => {
    h.install = 'not_installed';
    await openList();
    await press(line('No harness found'), 'error-line-fix');
    await waitFor(() => expect(useHarnessLoginStore.getState().open).toBe(true));
  });

  it('its own button runs once; put off, it is back when it says something else', async () => {
    const again = vi.fn();
    h.setSetup({ warning: { ...stalled, action: { label: 'Run setup again', onClick: again } } });
    await openList();
    await press(line('Setup stalled'), 'error-line-fix');
    expect(again).toHaveBeenCalledOnce();

    await userEvent.click(screen.getByTestId('errors-dismiss-all'));
    await waitFor(() => expect(screen.queryByTestId('warnings-popover-trigger')).toBeNull());
    act(() => h.setSetup({ warning: { ...stalled, description: 'A different install failed.' } }));
    expect((await trigger()).textContent).toBe('1');
  });

  it('something to tidy is listed below and not counted', async () => {
    ingestCleanupSummary({ empty_count: 56, threshold: 10 } as never);
    await openList();
    expect((await trigger()).textContent).toBe('');
    await press(screen.getByTestId('error-update'), 'error-update-act');
    expect(String(h.openDock.mock.calls[0][0])).toContain('projects/cleanup');
  });

  it('an update installs in the background, and its line shows the run', async () => {
    h.update = true;
    const launch = vi.spyOn(AgenticProcess, 'launch').mockResolvedValue({ id: 'run-1' } as AgenticProcess);
    // The line is drawn from the version the last check read, so the install asks for a re-check at its end.
    const refreshStatusAfter = vi.fn(() => Promise.resolve());
    const computeNode = { refreshStatusAfter } as never;
    vi.spyOn(dataContext, 'getContextEntity').mockImplementation((key) =>
      key === ContextEntitiesEnum.CurrentComputeNodeTypeId ? computeNode : null,
    );
    const view = await openList();
    expect(screen.getByTestId('error-update').textContent).toContain('Codex—0.169.0 is available');
    await press(screen.getByTestId('error-update'), 'error-update-act');
    await waitFor(() => expect(refreshStatusAfter).toHaveBeenCalledWith('run-1'));
    const { scratch, background, launchPrompt, target } = launch.mock.calls[0][0];
    expect([scratch, background]).toEqual([true, true]);
    expect(launchPrompt).toContain('Codex 0.154.0 → 0.169.0 available');
    expect(launchPrompt).toContain('brew upgrade codex');
    expect(screen.queryByTestId('process-status-line')).toBeNull();

    const run = Object.assign(Object.create(AgenticProcess.prototype), {
      id: 'run-1',
      name: 'Codex update',
      status: 'waiting.question',
      worker_status: 'pending_user',
      pty_mode: false,
      session_id: 's1',
    });
    h.runs = { [target as string]: [run] };
    view.rerender(app());
    await userEvent.click(await screen.findByTestId('process-status-line-open-terminal'));
    expect(h.openDock).toHaveBeenCalledWith(run.terminalDockPointer);
  });

  // The hub holds no checkouts and has no such action: asking it answered 400 on every project page.
  it.each([
    ['desktop', 1],
    ['hub', 0],
  ])('on the %s, a project asks for its dependency updates %i time(s)', async (kind, times) => {
    const readiness = vi.spyOn(Project, 'setupRequirements').mockResolvedValue(null);
    const check = vi.spyOn(Project, 'checkDependencyUpdates').mockResolvedValue([]);
    dataContext.bootstrapInfo = { env: { env_name: kind }, runtime: { kind } } as never;
    const project = new Project({ id: crypto.randomUUID(), name: 'demo' });
    vi.spyOn(dataContext, 'getContextEntity').mockImplementation((key) =>
      key === ContextEntitiesEnum.CurrentProjectTypeId ? project : null,
    );
    render(app());
    await waitFor(() => expect(readiness).toHaveBeenCalled());
    expect(check).toHaveBeenCalledTimes(times);
  });
});
