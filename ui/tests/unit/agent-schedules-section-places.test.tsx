/**
 * AgentSchedulesSection hydration and lazy dialog loading:
 *  1. Passes `agentTypeId` directly to `useAgentPlaces` so the deployment query
 *     starts on mount and enables `agent-resource-add-schedule` even before
 *     `useEntity<Agent>` finishes hydrating.
 *  2. Defers importing `AgentScheduleSection` (CronForm / RunsOnPicker) until
 *     the user opens the schedules manager dialog via `+`.
 */
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render as rtlRender, screen } from '@testing-library/react';
import type React from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { Agent, Deployment, TypeId } from '@sdk';

const h = vi.hoisted(() => ({
  entityAgent: null as Agent | null,
  placesArgs: [] as unknown[],
  places: [] as Array<{ deployment: Deployment; is_local: boolean }>,
  scheduleSectionImports: 0,
}));

vi.mock('@sdk/react/hooks', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@sdk/react/hooks')>();
  return {
    ...actual,
    useEntity: () => ({ data: h.entityAgent }),
  };
});

vi.mock('@src/components/assets/editor/agent-profile/use-agent-places', () => ({
  useAgentPlaces: (arg: unknown) => {
    h.placesArgs.push(arg);
    return { places: h.places, reload: vi.fn() };
  },
}));

vi.mock('@src/components/assets/editor/agent-profile/agent-schedule-helpers', () => ({
  scheduleOf: () => ({ expr: undefined, sched_trigger_type: 'cron', timezone: null, prompt: '' }),
  useAgentSchedules: () => ({ schedules: [], isLoading: false, refetch: vi.fn() }),
  useScheduleLabels: () => ({
    once: (w: string) => w,
    daily: (t: string) => t,
    weekly: (d: string, t: string) => `${d} ${t}`,
    monthly: (d: string, t: string) => `${d} ${t}`,
    every: (i: string) => i,
    cron: (e: string) => e,
  }),
}));

vi.mock('@src/components/assets/editor/agent-profile/AgentScheduleSection', () => {
  h.scheduleSectionImports += 1;
  return {
    AgentScheduleSection: () => <div data-testid="mock-agent-schedule-section" />,
  };
});

vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openDock: vi.fn() }, currentDock: null }),
}));

import { I18nProvider } from '@lingui/react';
import { i18n } from '@lingui/core';
import { AgentSchedulesSection } from '@src/components/agent-resources/AgentSchedulesSection';

i18n.load('en', {});
i18n.activate('en');

function render(ui: React.ReactElement) {
  return rtlRender(ui, {
    wrapper: ({ children }) => <I18nProvider i18n={i18n}>{children}</I18nProvider>,
  });
}

afterEach(() => {
  cleanup();
  h.entityAgent = null;
  h.placesArgs = [];
  h.places = [];
});

describe('AgentSchedulesSection', () => {
  it('queries places directly from agentTypeId and defers AgentScheduleSection until opened', async () => {
    const agentTypeId = new TypeId(Agent.type, '11111111-1111-4111-8111-111111111111');
    const localDeployment = new Deployment({
      id: '22222222-2222-4222-8222-222222222222',
      name: 'local',
      deployment_name: 'local',
      target: { provider: 'local', scope: 'local' },
    });
    h.places = [{ deployment: localDeployment, is_local: true }];
    h.entityAgent = null;

    const { rerender } = render(<AgentSchedulesSection agentTypeId={agentTypeId} />);

    expect(h.placesArgs[0]).toBe(agentTypeId);
    const addBtn = screen.getByTestId('agent-resource-add-schedule');
    expect(addBtn).toBeEnabled();
    expect(h.scheduleSectionImports).toBe(0);

    h.entityAgent = new Agent({ id: agentTypeId.id, name: 'brief', auto_launch_prompt: 'hi' });
    rerender(<AgentSchedulesSection agentTypeId={agentTypeId} />);
    fireEvent.click(addBtn);

    expect(await screen.findByTestId('mock-agent-schedule-section')).toBeInTheDocument();
    expect(h.scheduleSectionImports).toBe(1);
  });
});
