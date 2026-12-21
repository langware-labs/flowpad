/**
 * AgentSchedulesSection dialog closes immediately when a navigation link inside
 * AgentScheduleSection (Runs / Open trigger / schedule name) is clicked, so a
 * fast `history.pushState` -> `goBack()` before React commits the lazy target
 * view never leaves `agent-schedules-dialog` and its Radix overlay stuck over
 * the agent editor.
 */
import '@testing-library/jest-dom/vitest';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render as rtlRender, screen } from '@testing-library/react';
import { i18n } from '@lingui/core';
import { I18nProvider } from '@lingui/react';
import type React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Agent, Deployment, Trigger, TypeId, type AutomationSummary } from '@sdk';

const h = vi.hoisted(() => ({
  entityAgent: null as Agent | null,
  places: [] as Array<{ deployment: Deployment; is_local: boolean }>,
  openDock: vi.fn(),
  rows: [] as AutomationSummary[],
}));

vi.mock('@sdk/react/hooks', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@sdk/react/hooks')>();
  return {
    ...actual,
    useEntity: () => ({ data: h.entityAgent }),
  };
});

vi.mock('@src/components/assets/editor/agent-profile/use-agent-places', () => ({
  useAgentPlaces: () => ({ places: h.places, reload: vi.fn() }),
}));

vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock: h.openDock }, currentDock: null }),
}));

vi.mock('@src/notifications', () => ({
  notify: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() },
}));
vi.mock('@src/components/assets/delete-asset-modal', () => ({ showDeleteAssetModal: vi.fn() }));
vi.mock('@src/hooks/useContext', () => ({ useContext: () => ({ project: { id: 'p1' } }) }));
vi.mock('@src/hooks/use-cloud-login-gate', () => ({
  useCloudLoginGate: () => vi.fn(() => Promise.resolve({ ok: true as const })),
}));

import { AgentSchedulesSection } from '@src/components/agent-resources/AgentSchedulesSection';

i18n.load('en', {});
i18n.activate('en');

const AGENT_ID = '11111111-1111-4111-8111-111111111111';
const DEPLOYMENT_ID = '22222222-2222-4222-8222-222222222222';
const AGENT_KEY = `agent-${AGENT_ID}`;

function render(ui: React.ReactElement) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return rtlRender(
    <QueryClientProvider client={client}>
      <I18nProvider i18n={i18n}>{ui}</I18nProvider>
    </QueryClientProvider>,
  );
}

function makeSchedule(): AutomationSummary {
  return {
    id: 't1',
    name: 'Morning brief',
    description: '',
    kind: 'schedule',
    group: 'project',
    project_id: 'p1',
    enabled: true,
    when: {
      kind: 'schedule',
      text: 'Daily at 09:00',
      schedule: { preset: 'daily', expr: '0 9 * * *', sched_type: 'cron', time: '09:00', timezone: 'UTC' },
    },
    then: [{ kind: 'run_agent', text: 'Run brief', target: AGENT_KEY, prompt: 'Brief me' }],
    recent_failures: 0,
    recent_runs: 1,
    last_runs: [],
    passed_over: 0,
    fires: 1,
    tested: true,
    read_only: false,
    asset_ref: '/w/agents/brief/agentic-assets/trigger/morning',
    place: { kind: 'local', label: 'This computer', deployment_id: DEPLOYMENT_ID },
    agent_type_id: AGENT_KEY,
    parent_type_id: AGENT_KEY,
    source: 'local',
  } as AutomationSummary;
}

beforeEach(() => {
  const localDeployment = new Deployment({
    id: DEPLOYMENT_ID,
    name: 'local',
    deployment_name: 'local',
    target: { provider: 'local', scope: 'local' },
  });
  h.entityAgent = new Agent({ id: AGENT_ID, name: 'brief', enabled: true, auto_launch_prompt: 'Brief me' });
  h.places = [{ deployment: localDeployment, is_local: true }];
  h.rows = [makeSchedule()];
  vi.spyOn(Trigger, 'overview').mockImplementation(() => Promise.resolve({ rows: h.rows, warnings: [] }));
});

afterEach(() => {
  cleanup();
  h.entityAgent = null;
  h.places = [];
  h.rows = [];
  vi.restoreAllMocks();
  vi.clearAllMocks();
});

// flowpad:capsule tag
// version: 1
// data:
//   tags:
//     breadcrumb.test.schedules_dialog_navigation.rules: FAILING? Read breadcrumb.test.schedules_dialog_navigation.rules
//       before editing AgentSchedulesSection or AgentScheduleSection
// flowpad:endcapsule tag
describe('AgentSchedulesSection dialog navigation', () => {
  it('closes agent-schedules-dialog immediately when clicking Runs', async () => {
    render(<AgentSchedulesSection agentTypeId={new TypeId(Agent.type, AGENT_ID)} />);

    fireEvent.click(screen.getByTestId('agent-resource-add-schedule'));
    expect(await screen.findByTestId('agent-schedules-dialog')).toBeInTheDocument();

    const runsBtn = await screen.findByTestId('agent-schedule-runs-0');
    fireEvent.click(runsBtn);

    expect(h.openDock).toHaveBeenCalledTimes(1);
    expect(h.openDock.mock.calls[0][0].viewType).toBe('process-runs');
    expect(screen.queryByTestId('agent-schedules-dialog')).not.toBeInTheDocument();
  });

  it('closes agent-schedules-dialog immediately when clicking Open trigger or the schedule title', async () => {
    render(<AgentSchedulesSection agentTypeId={new TypeId(Agent.type, AGENT_ID)} />);

    fireEvent.click(screen.getByTestId('agent-resource-add-schedule'));
    expect(await screen.findByTestId('agent-schedules-dialog')).toBeInTheDocument();
    fireEvent.click(await screen.findByTestId('agent-schedule-trigger-0'));

    expect(h.openDock).toHaveBeenCalledTimes(1);
    expect(h.openDock.mock.calls[0][0].viewType).toBe('automations');
    expect(screen.queryByTestId('agent-schedules-dialog')).not.toBeInTheDocument();

    // Re-open and click the schedule name link (`agent-schedule-open-0`)
    fireEvent.click(screen.getByTestId('agent-resource-add-schedule'));
    expect(await screen.findByTestId('agent-schedules-dialog')).toBeInTheDocument();
    fireEvent.click(await screen.findByTestId('agent-schedule-open-0'));

    expect(h.openDock).toHaveBeenCalledTimes(2);
    expect(h.openDock.mock.calls[1][0].viewType).toBe('automations');
    expect(screen.queryByTestId('agent-schedules-dialog')).not.toBeInTheDocument();
  });
});
