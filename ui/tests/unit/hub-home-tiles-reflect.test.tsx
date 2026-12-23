// tag[breadcrumb.test.hub_home_queries.rules]
/**
 * `useHubHomeTiles()` on desktop (`/dock/hub/home` when `supported_pages` includes `desk`):
 * must send `Hub-Reflect: true` on its agent and deployment list queries so the desktop
 * backend reflects them to the hub and returns `expand.roles` (local SQLite strips roles).
 * Without `expand.roles`, owned agents read as `own: false` and a lone deployment collapses
 * out of `selection.listed`, hiding `home-deployment-row`.
 */
import { act, renderHook, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { Agent, dataManager, QueryRequest, setSupportedPagesForHubMode } from '@sdk';
import apiClient from '@sdk/client';
import {
  ALL_AGENTS,
  ALL_DEPLOYMENTS,
  HUB_AGENTS,
  HUB_DEPLOYMENTS,
} from '@src/components/asset-counters/agent-counters';
import { useHubHomeTiles } from '@src/components/home-tiles/HomeTiles';

vi.mock('@src/hooks/use-cloud-authed', () => ({ useCloudAuthed: () => signedIn.value }));
const signedIn = vi.hoisted(() => ({ value: true }));

const AGENT_ID = '11111111-1111-4111-8111-111111111111';
const DEPLOYMENT_ID = '22222222-2222-4222-8222-222222222222';

const wrapper = ({ children }: { children: React.ReactNode }) => <MemoryRouter>{children}</MemoryRouter>;

describe('QueryRequest.hubReflect + useHubHomeTiles', () => {
  beforeEach(async () => {
    setSupportedPagesForHubMode(['desk', 'hub']);
    await dataManager.clearCache();
    vi.restoreAllMocks();
  });

  afterEach(() => {
    setSupportedPagesForHubMode(['desk', 'hub']);
    vi.restoreAllMocks();
  });

  it('gives hubReflect queries a distinct cache key from local queries', () => {
    expect(HUB_AGENTS.hubReflect).toBe(true);
    expect(ALL_AGENTS.hubReflect).toBe(false);
    expect(HUB_AGENTS.key).not.toBe(ALL_AGENTS.key);
    expect(HUB_DEPLOYMENTS.key).not.toBe(ALL_DEPLOYMENTS.key);
    expect(new QueryRequest({ type: Agent.type, hubReflect: true }).key).not.toBe(
      new QueryRequest({ type: Agent.type }).key,
    );
  });

  it('sends Hub-Reflect on desktop so owned hub agents keep their roles and list a lone deployment', async () => {
    const calls: Array<{ url: string; hubReflect: string | undefined }> = [];
    vi.spyOn(apiClient, 'get').mockImplementation((async (
      url: string,
      config?: { headers?: Record<string, string> },
    ) => {
      const hubReflect = config?.headers?.['Hub-Reflect'];
      calls.push({ url, hubReflect });
      if (url.endsWith('/agent')) {
        // Mirrors real desktop behavior: local SQLite returns expand.roles = null;
        // Hub-Reflect: true proxies to the hub, which returns expand.roles = ['owner'].
        return [
          {
            type: 'agent',
            id: AGENT_ID,
            name: 'procurement',
            expand: { roles: hubReflect === 'true' ? ['owner'] : null },
          },
        ];
      }
      if (url.endsWith('/deployment')) {
        return [
          {
            type: 'deployment',
            id: DEPLOYMENT_ID,
            name: 'prod',
            main_agent_id: `agent-${AGENT_ID}`,
            target: { provider: 'e2b', scope: 'cloud' },
            status: { sync_state: 'current', provider_state: 'running' },
          },
        ];
      }
      return [];
    }) as never);

    const { result } = renderHook(() => useHubHomeTiles(), { wrapper });

    await waitFor(() => expect(result.current.agents[0]?.deployments).toHaveLength(1));
    const tile = result.current.agents[0];
    expect(tile.own).toBe(true);
    expect(tile.deployments.map((d) => d.id)).toEqual([DEPLOYMENT_ID]);

    act(() => {
      result.current.select(tile.key);
    });
    expect(result.current.selection.listed.map((d) => d.id)).toEqual([DEPLOYMENT_ID]);

    const agentCall = calls.find((c) => c.url.endsWith('/agent'));
    const deploymentCall = calls.find((c) => c.url.endsWith('/deployment'));
    expect(agentCall?.hubReflect).toBe('true');
    expect(deploymentCall?.hubReflect).toBe('true');
  });

  it('does not add a row created on this machine to the hub list', async () => {
    vi.spyOn(apiClient, 'get').mockResolvedValue([] as never);
    const seen: number[] = [];
    const off = await dataManager.watchQuery<Agent>(
      new QueryRequest({ type: Agent.type, hubReflect: true, callback: (rows) => void seen.push(rows.length) }),
    );
    // The frame the store hears on a create made here.
    (dataManager as unknown as { onDataOp(t: string, op: string, data: object): void }).onDataOp(
      `agent-${AGENT_ID}`,
      'create',
      { type: Agent.type, id: AGENT_ID, name: 'local' },
    );
    await new Promise((resolve) => setTimeout(resolve, 0));
    expect(seen.every((n) => n === 0)).toBe(true);
    off();
  });

  it('asks the hub nothing while signed out', () => {
    signedIn.value = false;
    const get = vi.spyOn(apiClient, 'get').mockResolvedValue([] as never);
    const { result } = renderHook(() => useHubHomeTiles(), { wrapper });
    expect(result.current.agents).toEqual([]);
    expect(get.mock.calls.filter(([url]) => /\/(agent|deployment)$/.test(String(url)))).toEqual([]);
    signedIn.value = true;
  });

  it('omits the Hub-Reflect header when already running against the hub directly', async () => {
    setSupportedPagesForHubMode(['hub']);
    let receivedHeaders: Record<string, string> | undefined;
    vi.spyOn(apiClient, 'get').mockImplementation((async (
      _url: string,
      config?: { headers?: Record<string, string> },
    ) => {
      receivedHeaders = config?.headers;
      return [];
    }) as never);

    await dataManager.query<Agent>(HUB_AGENTS, true);
    expect(receivedHeaders?.['Hub-Reflect']).toBeUndefined();
  });
});
