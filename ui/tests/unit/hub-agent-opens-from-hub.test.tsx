/** An agent the hub home lists but this computer does not hold opens on the hub's page: its row is read on the hub. */
import '@src/i18n-init';
import { QueryClientProvider } from '@tanstack/react-query';
import { render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { dataManager, setSupportedPagesForHubMode, type Agent } from '@sdk';
import apiClient from '@sdk/client';
import { queryClient } from '@sdk/lazy';
import { TooltipProvider } from '@src/components/ui/tooltip';

vi.mock('@src/components/assets/editor/agent-profile/AgentProfileEditor', () => {
  const AgentProfileEditor = ({ agent }: { agent: Agent }) => <p data-testid="agent-page">{agent.name}</p>;
  return { AgentProfileEditor, default: AgentProfileEditor };
});

import { AssetEditorRouter } from '@src/components/assets/editor/AssetEditorRouter';

const AGENT_ID = '11111111-1111-4111-8111-111111111111';
const notHere = () => Object.assign(new Error('not found'), { response: { status: 404 }, status: 404 });

beforeEach(async () => {
  setSupportedPagesForHubMode(['desk', 'hub']);
  await dataManager.clearCache();
  vi.spyOn(apiClient, 'get').mockImplementation(((url: string, config?: { headers?: Record<string, string> }) => {
    const reflect = config?.headers?.['Hub-Reflect'];
    if (url.includes(`agent/${AGENT_ID}/record/refs`) && reflect === 'true')
      return Promise.resolve({
        record_folder_ref: null,
        main_ref: { path: 'agent.json', ref_type: 'file', read_only: false, type_id: `agent-${AGENT_ID}` },
      });
    if (url.includes(`agent/${AGENT_ID}`) && reflect === 'only')
      return Promise.resolve({ type: 'agent', id: AGENT_ID, name: 'on the hub' });
    return Promise.reject(notHere());
  }) as never);
});

afterEach(() => {
  queryClient.clear();
  vi.restoreAllMocks();
});

const open = (hubReflect: boolean) =>
  render(
    <QueryClientProvider client={queryClient}>
      <TooltipProvider>
        <MemoryRouter>
          <AssetEditorRouter pointer={`editor/agent/typeid/agent-${AGENT_ID}`} hubReflect={hubReflect} />
        </MemoryRouter>
      </TooltipProvider>
    </QueryClientProvider>,
  );

it('on the hub page', async () => {
  open(true);
  await waitFor(() => expect(screen.getByTestId('agent-page').textContent).toBe('on the hub'));
});

it('not on this computer’s own page: there it is missing', async () => {
  open(false);
  await waitFor(() => expect(screen.getByText(/Retry/)).toBeTruthy());
  expect(screen.queryByTestId('agent-page')).toBeNull();
});
