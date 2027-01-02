/**
 * The Automations screen, simple first: a sentence per automation with its
 * health, groups by whose it is, built-ins folded, failures named up front;
 * the builder with presets and Test beside it; a run that says what broke.
 *
 * The hooks layer is mocked — the screen's only door to the backend — so these
 * pin what the person sees and what each click asks for.
 */
import type { ReactElement } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render as mount, screen, waitFor, within } from '@testing-library/react';
import { Trigger, type AutomationRun, type AutomationSummary } from '@sdk';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const RULE = vi.hoisted(() => '3f1c2a9e-5b7d-4c8e-9a10-1b2c3d4e5f60');
const nav = vi.hoisted(() => ({ openDock: vi.fn() }));
const dock = vi.hoisted(() => ({ current: null as null | { pointer?: string; options?: Record<string, string> } }));
vi.mock('@src/navigation/useDockNavigation', () => ({
  // A plain dock, plus the one DockPointer method the rule page calls to put an option in the URL.
  useDockNavigation: () => ({
    navigation: nav,
    currentDock: dock.current && {
      ...dock.current,
      withOption: (key: string, value: string | null) => ({ ...dock.current, options: { ...dock.current?.options, [key]: value } }),
    },
  }),
  useCurrentDock: () => dock.current,
}));
vi.mock('@src/hooks/use-default-scope-filter', () => ({
  useDefaultScopeFilter: () => [{ mode: 'all' }, vi.fn(), 'p1'],
}));
vi.mock('@src/hooks/useContext', () => ({ useContext: () => ({ project: { id: 'p1' } }) }));
vi.mock('@src/components/stream-inbox-view/AttachedChannelsBar', () => ({ useAttachedChannels: () => ({ rows: [] }) }));
vi.mock('@src/notifications', () => ({
  notify: { success: vi.fn(), error: vi.fn() },
  useDiagnosisLinks: (pick: (s: { links: object }) => unknown) => pick({ links: {} }),
}));
const gate = vi.hoisted(() => ({ fn: vi.fn(() => Promise.resolve({ ok: true as const })) }));
// The window's errors, worked out from the automations a test has.
vi.mock('@src/components/errors/ErrorsProvider', async () => {
  const { errorsOf } = await import('@src/components/errors/errors-of');
  const rest = { sources: [], specFor: () => undefined, connections: [], alerts: [], warnings: [], marks: null, userId: '', now: new Date() };
  return { useErrors: () => ({ errors: errorsOf({ ...rest, automations: state.automations }), busy: new Map(), said: {} }) };
});
vi.mock('@src/hooks/use-cloud-login-gate', () => ({ useCloudLoginGate: () => gate.fn }));
vi.mock('@src/components/assets/editor/agent-profile/use-agent-places', () => ({
  useAgentPlaces: () => ({ places: [], reload: async () => undefined }),
}));
vi.mock('@src/hooks/entity-hooks', () => ({
  // One answer for every entity query the screen makes: an agent to pick, and (as a data source) a channel.
  useEntitiesQuery: () => ({ data: [{ id: 'a1', name: 'Chief of Staff', channel: 'gmail' }] }),
  // The message a rule was started from: none here.
  useEntity: () => ({ data: null }),
}));
// The Vibe chat a message automation is open beside: none, unless a test puts one here.
const beside = vi.hoisted(() => ({ chat: null as null | Record<string, unknown> }));
vi.mock('@src/hooks/use-chat-beside', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@src/hooks/use-chat-beside')>()),
  useChatBeside: () => beside.chat,
}));
const vibe = vi.hoisted(() => ({ task: null as null | import('@src/components/vibe-button/open-vibe-task').VibeTask }));
vi.mock('@src/components/vibe-button/VibeButton', () => ({
  VibeButton: (props: import('@src/components/vibe-button/open-vibe-task').VibeTask) => {
    vibe.task = props;
    return <button data-testid="automation-vibe" />;
  },
}));
// No tags are defined here: the rule page lists none to pick.
vi.mock('@src/components/tags/MessageTags', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@src/components/tags/MessageTags')>()),
  useTagDefinitions: () => [],
  useTagColors: () => new Map(),
}));
vi.mock('@sdk/react/hooks', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@sdk/react/hooks')>()),
  useTags: () => ({ tags: [] }),
}));

const state = vi.hoisted(() => ({
  automations: [] as AutomationSummary[],
  runs: [] as AutomationRun[],
  run: null as AutomationRun | null,
  tries: [] as Array<Record<string, unknown>>,
  cloudWarning: null as null | { error_code: string; message: string },
  mutate: {
    runOnce: vi.fn(),
    setEnabled: vi.fn(),
    setPackage: vi.fn(),
    save: vi.fn(),
    check: vi.fn(),
    remove: vi.fn(),
    decideOn: vi.fn(),
    tryRecent: vi.fn(),
  },
}));
const mutation = (fn: ReturnType<typeof vi.fn>) => ({
  mutate: fn,
  mutateAsync: fn,
  isPending: false,
  isSuccess: false,
  error: null,
  data: undefined,
  variables: undefined,
});
vi.mock('@src/hooks/automations/useAutomations', () => ({
  useFollowAutomation: () => undefined,
  usePrefetchAutomation: () => vi.fn(),
  useAutomations: () => ({ data: state.automations, isLoading: false, error: null, cloudWarning: state.cloudWarning }),
  useAutomation: (id: string | null) => ({ automation: state.automations.find((a) => a.id === id) ?? null }),
  useAutomationTrigger: (id: string | null) => ({
    data:
      id === RULE
        ? {
            id,
            name: 'Refunds',
            trigger_type: 'tag',
            tag_pattern: 'stream_inbox.*.message.projected',
            tag_scope: ['data_source:ds-1'],
            gate: { sentence: 'asks for a refund' },
            then: { run_agent: { agent: 'agent-a1', prompt: 'Go' } },
            enabled: true,
            isMessageRule: true,
          }
        : id
      ? {
          id,
          name: 'Morning',
          trigger_type: 'schedule',
          expr: '0 9 * * 1-5',
          sched_trigger_type: 'cron',
          enabled: true,
          actions: [{ action_type: 'run_agent', target_type_id: 'agent-a1', prompt: 'Go' }],
        }
      : null,
    error: null,
  }),
  useAutomationRuns: () => ({ data: state.runs, isLoading: false, error: null }),
  useAutomationRun: () => ({ data: state.run, error: null }),
  useNextRuns: () => ({
    data: { times: ['2026-10-06T06:00:00+00:00', '2026-10-07T06:00:00+00:00'], schedule: {}, text: '' },
    error: null,
    isFetching: false,
  }),
  useBusMap: () => ({ data: { event_types: [], forwarded_patterns: [] } }),
  useAutomationSamples: () => ({ data: [], isFetching: false }),
  useRunOnce: () => mutation(state.mutate.runOnce),
  useExistingCount: () => ({ data: 0 }),
  useRunOnExisting: () => mutation(vi.fn()),
  useSetAutomationEnabled: () => mutation(state.mutate.setEnabled),
  useSetPackageEnabled: () => mutation(state.mutate.setPackage),
  useSaveAutomation: () => mutation(state.mutate.save),
  useAutomationCheck: () => mutation(state.mutate.check),
  useDeleteAutomation: () => mutation(state.mutate.remove),
  useDiscoverRules: () => mutation(vi.fn()),
  useRuleCode: () => ({ data: '', error: null, save: mutation(vi.fn()) }),
  useDecideOn: () => mutation(state.mutate.decideOn),
  useDecideOnRecent: () => ({ data: state.tries, isFetching: false, error: null, refetch: state.mutate.tryRecent }),
  useRunnableAgents: () => ({ data: [{ id: 'a1', name: 'Chief of Staff' }] }),
  useStartedLastHour: () => 0,
}));

import { AutomationsView } from '@src/components/automations/AutomationsView';

const when = {
  kind: 'schedule' as const,
  text: 'Every weekday at 09:00',
  schedule: { preset: 'weekdays' as const, expr: '0 9 * * 1-5', sched_type: 'cron', time: '09:00' },
};
const then = [
  { kind: 'run_agent' as const, text: 'Run Chief of Staff', target_name: 'Chief of Staff', target: 'agent-a1' },
];

function automation(patch: Partial<AutomationSummary>): AutomationSummary {
  return {
    id: 'a',
    name: 'Morning',
    description: '',
    kind: 'schedule',
    group: 'mine',
    enabled: true,
    when,
    then,
    recent_failures: 0,
    recent_runs: 0,
    fires: 0,
    tested: true,
    read_only: false,
    ...patch,
  } as AutomationSummary;
}

function run(patch: Partial<AutomationRun>): AutomationRun {
  return {
    id: 'r1',
    automation_name: 'Morning',
    ts: new Date().toISOString(),
    status: 'succeeded',
    is_test: false,
    why: 'Scheduled',
    actions: ['run_agent'],
    ...patch,
  } as AutomationRun;
}

const queries = new QueryClient();
const render = (ui: ReactElement) =>
  mount(ui, { wrapper: ({ children }) => <QueryClientProvider client={queries}>{children}</QueryClientProvider> });

beforeEach(() => {
  dock.current = null;
  state.automations = [];
  state.runs = [];
  state.run = null;
  state.tries = [];
  state.cloudWarning = null;
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

describe('My automations', () => {
  it('with nothing yet, teaches what can start one', () => {
    render(<AutomationsView />);
    expect(screen.getByTestId('automation-kind-gallery')).toBeTruthy();
    fireEvent.click(screen.getByTestId('automation-kind-schedule'));
    const pointer = nav.openDock.mock.calls[0][0];
    expect(pointer.options).toEqual({ creating: 'schedule' });
  });

  it('with none of your own, Flowpad’s own are still listed, folded', () => {
    state.automations = [automation({ id: 'b', group: 'builtin', read_only: true })];
    render(<AutomationsView />);
    expect(screen.getByTestId('automation-kind-gallery')).toBeTruthy();
    fireEvent.click(screen.getByTestId('automations-builtin-toggle'));
    expect(screen.getByTestId('automation-row-b')).toBeTruthy();
  });

  it('Flowpad’s own are locked, except one it ships off: that switch is the person’s', () => {
    state.automations = [
      automation({ id: 'b', group: 'builtin', read_only: true, switchable: false }),
      automation({ id: 'u', group: 'builtin', read_only: true, switchable: true }),
    ];
    render(<AutomationsView />);
    fireEvent.click(screen.getByTestId('automations-builtin-toggle'));
    expect((screen.getByTestId('automation-toggle-b') as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByTestId('automation-toggle-u') as HTMLButtonElement).disabled).toBe(false);
  });

  it('a starter opens the builder prefilled', () => {
    render(<AutomationsView />);
    fireEvent.click(screen.getByTestId('automation-recipe-morning-briefing'));
    expect(nav.openDock.mock.calls[0][0].options).toEqual({ creating: 'schedule', recipe: 'morning-briefing' });
  });

  it('each row is its name over IF its when, THEN what it does — its facts live on its page', () => {
    state.automations = [
      automation({ id: 'a1', name: 'Morning triage', description: 'Weekday triage', last_run: run({ status: 'succeeded' }), next_run: '2026-10-06T06:00:00+00:00' }),
    ];
    render(<AutomationsView />);
    const row = screen.getByTestId('automation-row-a1');
    expect(row.textContent).toMatch(/^Morning triage\s*If\s*Every weekday at 09:00\s*Then\s*run Chief of Staff/);
    expect(row.getAttribute('title')).toBe('Morning triage\nWeekday triage');
    expect(screen.queryByTestId('automation-last-a1')).toBeNull();
  });

  it('groups by whose it is and folds Flowpad’s own into one healthy line', () => {
    state.automations = [
      automation({ id: 'p', group: 'project', project_id: 'p1' }),
      automation({ id: 'm', group: 'mine' }),
      automation({ id: 'b', group: 'builtin', read_only: true }),
    ];
    render(<AutomationsView />);
    expect(within(screen.getByTestId('automations-group-project')).getByTestId('automation-row-p')).toBeTruthy();
    expect(within(screen.getByTestId('automations-group-mine')).getByTestId('automation-row-m')).toBeTruthy();
    expect(screen.queryByTestId('automation-row-b')).toBeNull();
    expect(screen.getByTestId('automations-builtin-toggle').textContent).toContain('All healthy');
    fireEvent.click(screen.getByTestId('automations-builtin-toggle'));
    expect(screen.getByTestId('automation-row-b')).toBeTruthy();
  });

  it('a failure is said on its own line, and its chip has the way out', () => {
    state.automations = [
      automation({ id: 'f', name: 'Doc linter', last_run: run({ status: 'failed', error: 'boom' }) }),
    ];
    render(<AutomationsView />);
    const chip = within(screen.getByTestId('automation-row-f')).getByTestId('error-chip');
    expect(chip.textContent).toBe('Failed');
    fireEvent.click(chip);
    expect(screen.getByTestId('error-card').textContent).toContain('Doc linter failed');
    expect(screen.getAllByTestId('error-fix').map((fix) => fix.textContent)).toEqual(['Run again', 'Diagnose & fix']);
    // The chip is not the line: the automation was not opened.
    expect(nav.openDock).not.toHaveBeenCalled();
  });

  it('status tabs filter, and an ended automation has no switch', () => {
    state.automations = [
      automation({ id: 'live', status: 'active' }),
      automation({ id: 'paused', enabled: false, status: 'off' }),
      automation({ id: 'once', status: 'done', fires: 1 }),
    ];
    render(<AutomationsView />);
    expect(screen.getByTestId('automations-status-done').textContent).toContain('1');
    expect(screen.getByTestId('automations-status-expired').textContent).toContain('0');
    expect(screen.queryByTestId('automation-toggle-once')).toBeNull();
    expect(screen.getByTestId('automation-toggle-live')).toBeTruthy();
    fireEvent.click(screen.getByTestId('automations-status-done'));
    expect(screen.queryByTestId('automation-row-live')).toBeNull();
    expect(screen.queryByTestId('automation-row-paused')).toBeNull();
    expect(screen.getByTestId('automation-row-once').textContent).toContain('Done · ran 1');
  });

  describe('search', () => {
    const search = (value: string) => fireEvent.change(screen.getByTestId('automations-search'), { target: { value } });
    const shown = () => screen.queryAllByTestId(/^automation-row-/).map((row) => row.dataset.automationId);

    it('finds a row by its name or by what its step is told, and the tabs count the matches', () => {
      state.automations = [
        automation({ id: 'deploy', name: 'Deploy check', status: 'active' }),
        automation({ id: 'ticket', name: 'Ticket', status: 'done', then: [{ ...then[0], prompt: 'Is the deploy ticket closed?' }] }),
        automation({ id: 'other', name: 'Morning', status: 'done' }),
        automation({ id: 'c', name: 'Classify incoming messages', group: 'builtin', classifier: true }),
      ];
      render(<AutomationsView />);
      search('DEPLOY');
      expect(shown()).toEqual(['deploy', 'ticket']);
      expect(screen.getByTestId('automations-status-done').textContent).toContain('1');
      expect(screen.getByTestId('automations-status-all').textContent).toContain('2');
    });

    it('with no match says so, and Clear search brings the list back', () => {
      state.automations = [automation({ id: 'a1' })];
      render(<AutomationsView />);
      search('zzz');
      expect(shown()).toEqual([]);
      expect(screen.getByTestId('automations-nothing').textContent).toContain('No automations match “zzz”');
      expect(screen.queryByTestId('automation-kind-gallery')).toBeNull();
      fireEvent.click(screen.getByTestId('automations-search-clear'));
      expect(shown()).toEqual(['a1']);
    });

    it('opens Flowpad’s own on a match', () => {
      state.automations = [
        automation({ id: 'a1' }),
        automation({ id: 'b', name: 'Background upkeep', group: 'builtin', read_only: true }),
        automation({ id: 'b2', name: 'Log settings', group: 'builtin', read_only: true }),
      ];
      render(<AutomationsView />);
      search('upkeep');
      expect(shown()).toEqual(['b']);
    });
  });

  it('the switch and Run now act without opening the automation', () => {
    state.automations = [automation({ id: 'a1' })];
    render(<AutomationsView />);
    fireEvent.click(screen.getByTestId('automation-toggle-a1'));
    expect(state.mutate.setEnabled).toHaveBeenCalledWith({ triggerId: 'a1', enabled: false }, expect.anything());
    fireEvent.click(screen.getByTestId('automation-run-once-a1'));
    expect(state.mutate.runOnce).toHaveBeenCalledWith({ triggerId: 'a1' }, expect.anything());
    expect(nav.openDock).not.toHaveBeenCalled();
  });
});

describe('where each automation runs', () => {
  it('a hub row groups by its project like a local one, says Flowpad cloud, and its actions go to the hub', () => {
    state.automations = [
      automation({
        id: 'cloud1',
        group: 'project',
        project_id: 'p1',
        source: 'hub',
        place: { kind: 'hub', label: 'Flowpad cloud' },
        agent_type_id: 'agent-a1',
      }),
    ];
    render(<AutomationsView />);
    const group = screen.getByTestId('automations-group-project');
    expect(within(group).getByTestId('automation-row-cloud1')).toBeTruthy();
    fireEvent.click(screen.getByTestId('automation-toggle-cloud1'));
    expect(state.mutate.setEnabled).toHaveBeenCalledWith(
      { triggerId: 'cloud1', enabled: false },
      expect.anything(),
    );
    fireEvent.click(screen.getByTestId('automation-run-once-cloud1'));
    expect(state.mutate.runOnce).toHaveBeenCalledWith({ triggerId: 'cloud1', source: 'hub' }, expect.anything());
  });

  it('says in one line when the cloud automations could not be read', () => {
    state.automations = [automation({ id: 'a1' })];
    state.cloudWarning = { error_code: 'CLOUD_SIGNED_OUT', message: 'Sign in to Flowpad cloud to see them.' };
    render(<AutomationsView />);
    expect(screen.getByTestId('automations-cloud-warning').textContent).toContain('Cloud automations not shown: Sign in to Flowpad cloud to see them.');
  });

  it('no warning, no line', () => {
    state.automations = [automation({ id: 'a1' })];
    render(<AutomationsView />);
    expect(screen.queryByTestId('automations-cloud-warning')).toBeNull();
  });

  it('a new schedule offers Flowpad cloud once it runs an agent with a prompt, and saves it on the hub', async () => {
    dock.current = { options: { creating: 'schedule' } };
    state.mutate.save.mockResolvedValue({ id: 'hub-1' });
    render(<AutomationsView />);
    const picker = () => screen.getByTestId<HTMLSelectElement>('runs-on-picker');
    const options = () => Array.from(picker().options).map((o) => o.value);
    expect(options()).toEqual(['local']);
    expect(screen.getByTestId('runs-on-cloud-hint')).toBeTruthy();

    fireEvent.change(screen.getByTestId('then-agent'), { target: { value: 'agent-a1' } });
    fireEvent.change(screen.getByTestId('then-prompt'), { target: { value: 'Brief me' } });
    expect(options()).toEqual(['local', 'hub']);
    fireEvent.change(picker(), { target: { value: 'hub' } });
    fireEvent.click(screen.getByTestId('automation-save'));

    await waitFor(() => expect(state.mutate.save).toHaveBeenCalledTimes(1));
    expect(gate.fn).toHaveBeenCalled();
    const [args] = state.mutate.save.mock.calls[0];
    expect(args.cloud).toMatchObject({ agent: 'agent-a1', prompt: 'Brief me', project_id: 'p1' });
    expect(args.triggerId).toBeNull();
    expect(args.fields).toMatchObject({
      trigger_type: 'schedule',
      expr: '0 9 * * 1-5',
      // Always explicit: the hub reads an empty zone as UTC.
      timezone: Intl.DateTimeFormat().resolvedOptions().timeZone,
      actions: [{ action_type: 'run_agent', target_type_id: 'agent-a1', prompt: 'Brief me' }],
      project_id: 'p1',
    });
  });
});

describe('the builder', () => {
  it('a new schedule starts on presets, shows the next runs, and names what is missing', () => {
    dock.current = { options: { creating: 'schedule' } };
    render(<AutomationsView />);
    expect(screen.getByTestId('when-schedule-preset-weekdays').getAttribute('aria-checked')).toBe('true');
    expect(screen.getByTestId('when-next-runs').textContent).not.toContain('No future run');
    expect(screen.getByTestId('automation-problems').textContent).toContain('Pick the agent to run.');
    // Cron is the escape hatch, not the default.
    expect(screen.queryByTestId('when-schedule-cron')).toBeNull();
    fireEvent.click(screen.getByTestId('when-schedule-preset-cron'));
    expect(screen.getByTestId('when-schedule-cron')).toBeTruthy();
  });

  it('Check on an unsaved automation sends the builder fields, nothing is saved', () => {
    dock.current = { options: { creating: 'schedule', recipe: 'morning-briefing' } };
    render(<AutomationsView />);
    fireEvent.click(screen.getByTestId('test-check'));
    const [args] = state.mutate.check.mock.calls[0];
    expect(args.triggerId).toBeNull();
    expect(args.spec).toMatchObject({ trigger_type: 'schedule', expr: '0 9 * * 1-5', name: 'Morning briefing' });
    expect(state.mutate.save).not.toHaveBeenCalled();
  });

  it('the time zone is a button by the time — a chip only when it is not this computer\'s — and JSON is one click away', () => {
    dock.current = { options: { creating: 'schedule' } };
    render(<AutomationsView />);
    expect(screen.queryByTestId('when-schedule-advanced')).toBeNull();
    expect(screen.getByTestId('when-schedule-timezone-open')).toBeTruthy();
    expect(screen.queryByTestId('when-schedule-timezone-chip')).toBeNull();
    expect(screen.queryByTestId('automation-json-toggle')).toBeNull();
    fireEvent.click(screen.getByTestId('automation-advanced-toggle'));
    expect(screen.getByTestId('automation-json-toggle')).toBeTruthy();
  });

  it('a saved automation opens folded to three lines and unfolds into the presets it was made with', () => {
    state.automations = [automation({ id: 'a1', tested: false })];
    dock.current = { options: { trigger: 'a1' } };
    render(<AutomationsView />);
    // A saved automation opens as three lines; each unfolds to the form it was made with.
    expect(screen.queryByTestId('when-schedule-preset')).toBeNull();
    for (const block of ['automation-when', 'automation-runs-on', 'automation-then'])
      expect(screen.getByTestId(`${block}-summary`).textContent).not.toBe('');
    fireEvent.click(screen.getByTestId('automation-when-toggle'));
    fireEvent.click(screen.getByTestId('automation-then-toggle'));
    expect(screen.getByTestId('when-schedule-preset-weekdays').getAttribute('aria-checked')).toBe('true');
    expect((screen.getByTestId('then-prompt') as HTMLTextAreaElement).value).toBe('Go');
    expect(screen.getByTestId('automation-untested').textContent).toContain('Not tested yet');
    expect((screen.getByTestId('automation-save') as HTMLButtonElement).disabled).toBe(true);
  });

  it('Flowpad’s own can be checked and run, not changed', () => {
    state.automations = [automation({ id: 'b', group: 'builtin', read_only: true })];
    dock.current = { options: { trigger: 'b' } };
    render(<AutomationsView />);
    expect(screen.queryByTestId('automation-save')).toBeNull();
    expect(screen.queryByTestId('automation-delete')).toBeNull();
    expect(screen.getByTestId('test-check')).toBeTruthy();
  });

  it('agent activity is explained, not offered as a form', () => {
    dock.current = { options: { creating: 'agent_hook' } };
    render(<AutomationsView />);
    expect(screen.getByTestId('automation-agent-rules').textContent).toContain('trigger.py');
  });
});

describe('a run', () => {
  it('a failure says what went wrong first, and an event run can be replayed', () => {
    const failed = run({
      id: 'r9',
      trigger_id: 't1',
      status: 'failed',
      kind: 'event',
      error: 'OpenRouter daily limit reached',
      cause_tag: 'task.assigned',
      cause_target: 'task:1',
      cause_data: { title: 'Fix' },
    });
    state.run = failed;
    state.runs = [failed];
    dock.current = { pointer: 'runs', options: { run: 'r9' } };
    render(<AutomationsView />);
    expect(screen.getByTestId('run-detail-error').textContent).toContain('OpenRouter daily limit reached');
    expect(screen.getByTestId('run-detail-cause').textContent).toContain('Fix');
    fireEvent.click(screen.getByTestId('run-replay'));
    expect(state.mutate.runOnce).toHaveBeenCalledWith({
      triggerId: 't1',
      event: { tag: 'task.assigned', target: 'task:1', data: { title: 'Fix' } },
    });
  });

  it('one that stopped before its last step says why', () => {
    const steps = { 'step-1': { exit_code: 3, detail: 'The message links to no pull request.' } };
    const stopped = run({ id: 'r9', status: 'succeeded', wizard: { exit_code: 0, detail: '', stopped_at: 'step-1', steps } });
    state.run = stopped;
    state.runs = [stopped];
    dock.current = { pointer: 'runs', options: { run: 'r9' } };
    render(<AutomationsView />);
    expect(screen.getByTestId('run-detail-stopped').textContent).toContain('The message links to no pull request.');
  });

  it('a skip says why in words', () => {
    state.runs = [run({ id: 's1', status: 'skipped', reason_code: 'storm', why: 'x' })];
    dock.current = { pointer: 'runs' };
    render(<AutomationsView />);
    expect(screen.getByTestId('run-row-s1').textContent).toContain('fired too often');
  });
});

describe('what ran, and what it did', () => {
  it('each run says its kind', () => {
    state.runs = [run({ id: 'k1', kind: 'file', why: 'x', changed_path: '/w/a.md' })];
    dock.current = { pointer: 'runs' };
    render(<AutomationsView />);
    expect(screen.getByTestId('run-row-k1').querySelector('[data-kind="file"]')?.textContent).toContain('File');
  });

  it('a run shows its steps in words, and an agent step can be opened', () => {
    state.automations = [
      automation({
        id: 't1',
        then: [
          {
            kind: 'run_agent',
            text: 'Run Chief of Staff',
            target: 'agent-550e8400-e29b-41d4-a716-446655440000',
            target_name: 'Chief of Staff',
            prompt: 'Summarize',
          },
          {
            kind: 'builtin_step',
            text: 'Run transcript streamer route',
            target_name: 'transcript streamer route',
            detail: 'Routes a transcript change to its streamer.',
          },
        ],
      }),
    ];
    state.run = run({ id: 'r5', trigger_id: 't1', kind: 'schedule', actions: ['run_agent', 'callback'] });
    state.runs = [state.run];
    dock.current = { pointer: 'runs', options: { run: 'r5' } };
    render(<AutomationsView />);
    const steps = screen.getByTestId('then-steps');
    expect(steps.textContent).toContain('Chief of Staff');
    expect(steps.textContent).toContain('Routes a transcript change to its streamer.');
    expect(steps.textContent).not.toContain('callback');
    fireEvent.click(screen.getByTestId('then-step-open-0'));
    expect(nav.openDock.mock.calls.at(-1)?.[0].viewType).toBe('assets');
  });
});

describe('a package', () => {
  const AGENT = 'agent-8caeb94a-84d7-4d78-9f4b-0e41226380f4';
  const member = (id: string, whenText: string, kind: AutomationSummary['kind']) =>
    automation({ id, kind, group: 'project', parent_type_id: AGENT, parent_name: 'Team code review',
                 when: { kind, text: whenText } as AutomationSummary['when'] });

  it('is one line with one switch: IF the first condition +1 → THEN the agent; +1 lists them, a click shows the parts', async () => {
    state.automations = [member('answer', 'a message arrives', 'event'), member('pick', 'every 30 minutes', 'schedule')];
    render(<AutomationsView />);
    const line = screen.getByTestId(`package-row-${AGENT}`);
    expect(line.textContent).toMatch(/If\s*a message arrives\s*\+1\s*Then\s*Team code review/);
    expect(screen.queryByTestId('automation-row-answer')).toBeNull();

    fireEvent.click(screen.getByTestId(`package-toggle-${AGENT}`));
    expect(state.mutate.setPackage).toHaveBeenCalledWith({ parentTypeId: AGENT, on: false }, expect.anything());

    fireEvent.click(screen.getByTestId(`package-conditions-${AGENT}`));
    expect((await screen.findByTestId('package-condition-pick')).textContent).toBe('every 30 minutes');

    fireEvent.click(line);
    const parts = screen.getByTestId(`package-members-${AGENT}`);
    expect(within(parts).getAllByText(/^If$/)).toHaveLength(2);
    expect(parts.querySelector('[role="switch"]')).toBeNull();
  });

  it('stays whole when a search matches one of its rules: its switch still speaks for all of them', () => {
    state.automations = [
      { ...member('answer', 'a message arrives', 'event'), name: 'Answer' },
      { ...member('pick', 'every 30 minutes', 'schedule'), name: 'Pick', enabled: false },
    ];
    render(<AutomationsView />);
    fireEvent.change(screen.getByTestId('automations-search'), { target: { value: 'answer' } });
    expect(screen.getByTestId(`package-conditions-${AGENT}`).textContent).toBe('+1');
    expect(screen.getByTestId(`package-toggle-${AGENT}`).getAttribute('aria-checked')).toBe('false');
  });
});

describe('a rule on messages arriving', () => {
  it('is the first card, and its starters open the two-box screen', () => {
    render(<AutomationsView />);
    const cards = screen.getAllByTestId(/^automation-kind-(message|schedule|event|file|agent_hook)$/);
    expect(cards[0].getAttribute('data-testid')).toBe('automation-kind-message');
    fireEvent.click(screen.getByTestId('automation-recipe-refund-requests'));
    expect(nav.openDock.mock.calls[0][0].toUrl('/')).toBe('/dock/automations?creating=message&recipe=refund-requests');
  });

  it('a new rule from a message: two boxes, prefilled, saved as a gate and a then', () => {
    state.mutate.save.mockResolvedValue({ id: 'new-1' });
    dock.current = { options: { creating: 'message', source: 'a1', recipe: 'refund-requests' } };
    render(<AutomationsView />);
    expect(screen.getByTestId('message-rule-page')).toBeTruthy();
    const sentence = screen.getByTestId('message-rule-catch-text') as HTMLTextAreaElement;
    expect(sentence.value).toBe('asks for a refund or disputes a charge');
    expect(screen.getByTestId('message-rule-sources').getAttribute('data-sources')).toBe('a1');
    fireEvent.change(screen.getByTestId('message-rule-agent'), { target: { value: 'agent-a1' } });
    fireEvent.click(screen.getByTestId('automation-save'));
    const { fields } = state.mutate.save.mock.calls[0][0];
    expect(fields).toMatchObject({
      trigger_type: 'tag',
      tag_pattern: 'stream_inbox.*.message.projected',
      tag_scope: ['data_source:a1'],
      gate: { sentence: 'asks for a refund or disputes a charge' },
      then: { run_agent: { agent: 'agent-a1' } },
      enabled: true,
    });
    expect(fields.name).toBe('Asks for a refund or disputes a charge → Chief of Staff');
  });

  it('a new rule from a tag: no step, no condition until asked, no agent or try extras', () => {
    dock.current = { options: { creating: 'message', tag: 'stream_inbox.newsletter' } };
    render(<AutomationsView />);
    expect(screen.queryByTestId('rule-step-0')).toBeNull();
    for (const id of ['message-rule-catch-text', 'message-rule-fast-test', 'message-rule-try', 'message-rule-report-to'])
      expect(screen.queryByTestId(id)).toBeNull();
    fireEvent.click(screen.getByTestId('message-rule-add-condition'));
    expect(screen.getByTestId('message-rule-catch-text')).toBeTruthy();
    expect(screen.getByTestId('message-rule-try')).toBeTruthy();
  });

  it('the fast test asks the gate about the typed text, and the try list shows each verdict', async () => {
    state.tries = [
      { state: { message_id: 'm1', sender: 'Dana Levi <d@x>', subject: 'Charged twice', text: 'two charges' }, verdict: { met: true, confidence: 0.93 }, decided_at: null },
      { state: { message_id: 'm2', sender: 'Acme', subject: 'Invoice', text: 'attached' }, verdict: { caught: false, confidence: 0.08 }, decided_at: '2026-10-10T10:00:00Z' },
    ];
    state.automations = [automation({ id: RULE, kind: 'event', when: { kind: 'event', text: '', event: { pattern: 'stream_inbox.*.message.projected', title: '', description: '' } } })];
    dock.current = { options: { trigger: RULE } };
    render(<AutomationsView />);
    fireEvent.change(screen.getByTestId('message-rule-sample'), { target: { value: 'I was billed twice' } });
    fireEvent.click(screen.getByTestId('message-rule-fast-test-run'));
    await waitFor(() => expect(state.mutate.decideOn).toHaveBeenCalledWith({ triggerId: RULE, text: 'I was billed twice' }));
    // Edit the sentence: the fast test now tests the fields as typed, not the saved row.
    fireEvent.change(screen.getByTestId('message-rule-catch-text'), { target: { value: 'mentions a refund' } });
    fireEvent.click(screen.getByTestId('message-rule-fast-test-run'));
    await waitFor(() => expect(state.mutate.decideOn).toHaveBeenLastCalledWith(expect.objectContaining({ spec: expect.objectContaining({ gate: { sentence: 'mentions a refund' } }), text: 'I was billed twice' })));
    const rows = screen.getAllByTestId('message-rule-try-row');
    expect(rows.map((r) => r.getAttribute('data-verdict'))).toEqual(['yes', 'no']);
    expect(rows[1].textContent).toContain('decided');
  });
});

describe('a message automation beside a Vibe chat', () => {
  const CHAT = 'f669e1a9-572c-4fd2-9fd8-292c7838c7e1';
  const MESSAGE = 'c82a1115-2f20-42e0-aa2a-4658898b5873';
  const rule = (patch: Partial<AutomationSummary> = {}) =>
    automation({ id: RULE, kind: 'event', when: { kind: 'event', text: '', event: { pattern: 'stream_inbox.*.message.projected', title: '', description: '' } }, ...patch });
  /** The chat, having proposed `form` for a new automation (its only proposal, version 1). */
  const chat = (form?: Record<string, unknown>) => ({
    id: CHAT, setDisplayContext: vi.fn((_state: Record<string, unknown>) => Promise.resolve()),
    context_data: form ? { automation_form: { form, at: Object.fromEntries(Object.keys(form).map((k) => [k, 1])), version: 1 } } : {},
  });
  const archive = { steps: [{ id: 'a', ref: 'archive-conversation' }] };
  afterEach(() => {
    beside.chat = null;
    vibe.task = null;
  });

  it('takes the fields the chat names, keeps the ones being edited, and saves nothing until Save', async () => {
    dock.current = { options: { creating: 'message', tag: 'stream_inbox.sales', message: MESSAGE, conversation: 'c1', back: '/dock/stream_inbox' } };
    beside.chat = chat();
    const view = render(<AutomationsView />);
    fireEvent.click(screen.getByTestId('message-rule-add-condition'));
    fireEvent.change(screen.getByTestId('message-rule-catch-text'), { target: { value: 'asks for a call' } });
    beside.chat = chat({ then: archive });
    view.rerender(<AutomationsView />);
    expect(screen.getByTestId('rule-step-0').getAttribute('data-kind')).toBe('archive');
    expect(screen.getByTestId<HTMLTextAreaElement>('message-rule-catch-text').value).toBe('asks for a call');
    expect(state.mutate.save).not.toHaveBeenCalled();
    // A step the person takes out stays out: the proposal is taken once.
    fireEvent.click(screen.getByTestId('rule-step-remove-0'));
    expect(screen.queryByTestId('rule-step-0')).toBeNull();

    // Save: the chat is this automation's from here on. The page becomes the saved one, and does not leave the chat.
    const link = vi.spyOn(Trigger, 'linkChat').mockResolvedValue(undefined);
    state.mutate.save.mockResolvedValue({ id: 'new-1' });
    fireEvent.click(screen.getByTestId('rule-step-add'));
    fireEvent.click(screen.getByTestId('rule-step-kind-mark_read'));
    fireEvent.click(screen.getByTestId('automation-save'));
    await waitFor(() => expect(link).toHaveBeenCalledWith('new-1', CHAT));
    await waitFor(() => expect(nav.openDock).toHaveBeenCalled());
    expect(nav.openDock.mock.calls.map(([pointer]) => pointer.options)).toEqual([{ trigger: 'new-1', message: MESSAGE, conversation: 'c1', back: '/dock/stream_inbox' }]);
  });

  it('tells the chat the form as it is on screen, unsaved edits included, and offers no second chat', async () => {
    state.automations = [rule()];
    dock.current = { options: { trigger: RULE, message: MESSAGE } };
    // What it proposed for a new automation is not this one's.
    const session = chat({ name: 'Another', then: archive });
    beside.chat = session;
    render(<AutomationsView />);
    fireEvent.change(screen.getByTestId('message-rule-catch-text'), { target: { value: 'mentions a refund' } });
    await waitFor(() => expect(session.setDisplayContext).toHaveBeenLastCalledWith(
      expect.objectContaining({
        automation: { id: RULE, name: 'Refunds' },
        on: true,
        form: expect.objectContaining({ condition: 'mentions a refund', channels: ['data_source:ds-1'], then: { run_agent: { agent: 'agent-a1', prompt: 'Go' } } }),
        unsaved: ['condition'],
        message: MESSAGE,
      }),
    ));
    expect(screen.queryByTestId('automation-vibe')).toBeNull();
  });

  it('opens an automation whose steps cannot be read, and says so until they are chosen again', () => {
    const problem = "The steps of this automation can't be read.";
    state.automations = [rule({ then: [{ kind: 'nothing', text: 'Do nothing yet', problem }] as unknown as AutomationSummary['then'] })];
    dock.current = { options: { trigger: RULE } };
    render(<AutomationsView />);
    expect(screen.getByTestId('message-rule-then-problem').textContent).toBe(problem);
    fireEvent.click(screen.getByTestId('rule-step-add'));
    fireEvent.click(screen.getByTestId('rule-step-kind-archive'));
    expect(screen.queryByTestId('message-rule-then-problem')).toBeNull();
  });

  it('on its own offers the chat of this automation, which gets the unsaved edits; none where it cannot be changed', async () => {
    state.automations = [rule()];
    dock.current = { options: { trigger: RULE } };
    render(<AutomationsView />);
    fireEvent.change(screen.getByTestId('message-rule-catch-text'), { target: { value: 'mentions a refund' } });
    expect(vibe.task).toMatchObject({ chatKey: `automation:${RULE}`, beside: { options: { trigger: RULE } } });
    const propose = vi.spyOn(Trigger, 'propose').mockResolvedValue(undefined);
    await vibe.task!.onReady!({ id: CHAT } as never);
    expect(propose).toHaveBeenCalledWith(CHAT, RULE, { condition: 'mentions a refund' });
    cleanup();
    state.automations = [rule({ read_only: true })];
    render(<AutomationsView />);
    expect(screen.getByTestId('message-rule-page')).toBeTruthy();
    expect(screen.queryByTestId('automation-vibe')).toBeNull();
  });
});
