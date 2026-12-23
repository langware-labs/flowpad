// tag[breadcrumb.test.hub_home_queries.rules]
/**
 * `useHubHomeTiles()` on a desktop (`/dock/hub/home`): the hub's agents and deployments, read from the hub
 * (`Hub-Reflect: only`, so a desktop never answers with its own rows) and kept out of the SDK's cache, which
 * holds this computer's rows under the same ids.
 */
import '@src/i18n-init';
import { QueryClientProvider } from '@tanstack/react-query';
import { act, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react';
import type { ReactNode } from 'react';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Agent, dataManager, Deployment, setSupportedPagesForHubMode, TypeId, type IEntity } from '@sdk';
import apiClient from '@sdk/client';
import { queryClient } from '@sdk/lazy';
import { useEntity } from '@sdk/react/hooks';
import { HomeTiles, useHubHomeTiles } from '@src/components/home-tiles/HomeTiles';

const signedIn = vi.hoisted(() => ({ value: true }));
vi.mock('@src/hooks/use-cloud-authed', () => ({ useCloudAuthed: () => signedIn.value }));

const AGENT_ID = '11111111-1111-4111-8111-111111111111';
const DEPLOYMENT_ID = '22222222-2222-4222-8222-222222222222';
const HUB_AGENT = { type: 'agent', id: AGENT_ID, name: 'procurement', expand: { roles: ['owner'] } };
const HUB_DEPLOYMENT = {
  type: 'deployment',
  id: DEPLOYMENT_ID,
  name: 'prod',
  main_agent_id: `agent-${AGENT_ID}`,
  target: { provider: 'e2b', scope: 'cloud' },
  status: { sync_state: 'current', provider_state: 'running' },
};

interface Asked {
  url: string;
  reflect: string | undefined;
}

/** The desktop's answers: the hub's rows by type, or a failure. */
function answers(rows: { agent?: IEntity[] | Error; deployment?: IEntity[] | Error }): Asked[] {
  const asked: Asked[] = [];
  vi.spyOn(apiClient, 'get').mockImplementation(((url: string, config?: { headers?: Record<string, string> }) => {
    asked.push({ url, reflect: config?.headers?.['Hub-Reflect'] });
    const type = /\/graph\/(agent|deployment)(\?|$)/.exec(url)?.[1];
    const answer = type === 'agent' ? rows.agent : type === 'deployment' ? rows.deployment : [];
    return answer instanceof Error ? Promise.reject(answer) : Promise.resolve(structuredClone(answer ?? []));
  }) as never);
  return asked;
}

const listsAsked = (asked: Asked[]) => asked.filter(({ url }) => /\/graph\/(agent|deployment)(\?|$)/.test(url));
const wrapper = ({ children }: { children: ReactNode }) => (
  <QueryClientProvider client={queryClient}>
    <MemoryRouter>{children}</MemoryRouter>
  </QueryClientProvider>
);
const cached = (type: string, id: string) => dataManager.getByTypeIdFromCache(new TypeId(type, id));

/** The frame the store hears when a row changes on this computer. */
const dataOp = (op: 'create' | 'update', row: { type: string; id: string }) =>
  (dataManager as unknown as { onDataOp(t: string, op: string, data: object): void }).onDataOp(
    `${row.type}-${row.id}`,
    op,
    row,
  );

describe('useHubHomeTiles on a desktop', () => {
  beforeEach(async () => {
    signedIn.value = true;
    setSupportedPagesForHubMode(['desk', 'hub']);
    queryClient.setDefaultOptions({ queries: { ...queryClient.getDefaultOptions().queries, retry: false } });
    await dataManager.clearCache();
  });

  afterEach(() => {
    queryClient.clear();
    vi.restoreAllMocks();
  });

  it('asks the hub, and only the hub, so an owned agent keeps its role and lists its deployment', async () => {
    const asked = answers({ agent: [HUB_AGENT], deployment: [HUB_DEPLOYMENT] });
    const { result } = renderHook(() => useHubHomeTiles(), { wrapper });
    await waitFor(() => expect(result.current.agents[0]?.deployments).toHaveLength(1));

    expect(result.current.agents[0].own).toBe(true);
    act(() => result.current.select(result.current.agents[0].key));
    expect(result.current.selection?.listed.map((d) => d.id)).toEqual([DEPLOYMENT_ID]);
    expect(listsAsked(asked).map(({ reflect }) => reflect)).toEqual(['only', 'only']);
  });

  it('leaves a deployment only the hub holds out of the cache, so its page reads it from the hub', async () => {
    answers({ agent: [HUB_AGENT], deployment: [HUB_DEPLOYMENT] });
    const { result } = renderHook(() => useHubHomeTiles(), { wrapper });
    await waitFor(() => expect(result.current.agents[0]?.deployments).toHaveLength(1));

    expect(cached(Deployment.type, DEPLOYMENT_ID)).toBeNull();
    expect(cached(Agent.type, AGENT_ID)).toBeNull();
    expect(result.current.agents[0].deployments[0].hubHeld).toBe(true);

    // The deployment page's own lookup: "not here" is what makes it ask the hub (`Deployment.fromHub`).
    vi.spyOn(apiClient, 'get').mockRejectedValue(Object.assign(new Error('not found'), { response: { status: 404 } }));
    const typeId = new TypeId(Deployment.type, DEPLOYMENT_ID);
    const page = renderHook(() => useEntity<Deployment>(typeId), { wrapper });
    await waitFor(() => expect(page.result.current.isLoading).toBe(false));
    expect(page.result.current.notFound).toBe(true);
  });

  it('never writes over the row this computer holds', async () => {
    const local = new Agent({ id: AGENT_ID, name: 'procurement', description: 'edited here' });
    const told = vi.fn();
    const off = dataManager.subscribe(local.typeId, told);
    answers({ agent: [{ ...HUB_AGENT, description: 'older, on the hub' } as IEntity], deployment: [] });
    const { result } = renderHook(() => useHubHomeTiles(), { wrapper });
    await waitFor(() => expect(result.current.agents).toHaveLength(1));

    expect(result.current.agents[0].agent?.description).toBe('older, on the hub');
    expect(cached(Agent.type, AGENT_ID)).toBe(local);
    expect(local.description).toBe('edited here');
    expect(told).not.toHaveBeenCalled();
    off();
  });

  it('is not changed, and not asked again, by rows created or updated on this computer', async () => {
    const asked = answers({ agent: [], deployment: [] });
    const { result } = renderHook(() => useHubHomeTiles(), { wrapper });
    await waitFor(() => expect(listsAsked(asked)).toHaveLength(2));
    const row = { type: Agent.type, id: AGENT_ID, name: 'local' };
    await act(async () => {
      dataOp('create', row);
      for (let i = 0; i < 5; i++) dataOp('update', row);
      await Promise.resolve();
    });
    expect(result.current.agents).toEqual([]);
    expect(listsAsked(asked)).toHaveLength(2);
  });

  it('says the lists did not load, and loads them on a retry', async () => {
    answers({ agent: new Error('hub unreachable'), deployment: [] });
    const Page = () => <HomeTiles home={useHubHomeTiles()} />;
    render(<Page />, { wrapper });
    await waitFor(() => expect(screen.getByRole('alert')).toBeTruthy());
    expect(screen.queryByTestId('project-agent-tile')).toBeNull();

    answers({ agent: [HUB_AGENT], deployment: [HUB_DEPLOYMENT] });
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(screen.getByTestId('project-agent-tile')).toBeTruthy());
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('asks nothing while signed out', () => {
    signedIn.value = false;
    const asked = answers({});
    const { result } = renderHook(() => useHubHomeTiles(), { wrapper });
    expect(result.current.agents).toEqual([]);
    expect(result.current.loadFailed).toBeUndefined();
    expect(listsAsked(asked)).toEqual([]);
  });

  it('on the hub itself, reads its own live lists without the header', async () => {
    setSupportedPagesForHubMode(['hub']);
    const asked = answers({ agent: [HUB_AGENT], deployment: [HUB_DEPLOYMENT] });
    const { result, unmount } = renderHook(() => useHubHomeTiles(), { wrapper });
    await waitFor(() => expect(result.current.agents[0]?.deployments).toHaveLength(1));
    expect(listsAsked(asked).every(({ reflect }) => reflect === undefined)).toBe(true);
    unmount();
    setSupportedPagesForHubMode(['desk', 'hub']);
  });
});
