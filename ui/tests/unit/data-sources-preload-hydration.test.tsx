/**
 * Data-sources and stream-inbox cold-load hydration:
 *  1. `preloadDockModules` preloads only the active route's lazy chunks for
 *     `/dock/stream_inbox`, `/dock/agent/<id>/stream_inbox`, and each
 *     `/dock/data-sources` sub-route without pulling unused sibling views.
 *  2. `DataSourceDialog` does not query `/api/v1/data_source/place` while
 *     closed (`open={false}`), and queries it once opened.
 */
import '@testing-library/jest-dom/vitest';
import { act, cleanup, render } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { DataDriver, Project, TypeId, User } from '@sdk';
import apiClient from '@sdk/client';

const hoisted = vi.hoisted(() => ({
  specs: [] as unknown[],
  project: null as unknown,
}));

vi.mock('@src/components/data-sources/use-source-specs', async (original) => ({
  ...(await original<typeof import('@src/components/data-sources/use-source-specs')>()),
  useSourceSpecs: () => ({
    specs: hoisted.specs,
    specFor: (name: string) => (hoisted.specs as { name: string }[]).find((s) => s.name === name),
  }),
}));
vi.mock('@src/hooks/useContext', () => ({ useContext: () => ({ project: hoisted.project }) }));
vi.mock('@src/hooks/use-cloud-login-gate', () => ({ useCloudLoginGate: () => () => Promise.resolve({ ok: true }) }));
vi.mock('@src/notifications', () => ({
  notify: { error: vi.fn(), success: vi.fn(), info: vi.fn(), warning: vi.fn() },
}));

const { DataSourceDialog } = await import('@src/components/data-sources/DataSourceDialog');
const { TooltipProvider } = await import('@src/components/ui/tooltip');

const PRELOAD_MODULES = {
  streamInbox: '@src/components/stream-inbox-view/StreamInboxView',
  agentStreamInbox: '@src/components/stream-inbox-view/AgentStreamInboxView',
  dataSourcesView: '@src/components/data-sources/DataSourcesView',
  dataSourcePage: '@src/components/data-sources/DataSourcePage',
  dataDriversView: '@src/components/data-sources/DataDriversView',
  messageChannelsList: '@src/components/data-sources/MessageChannelsList',
  conversationPanel: '@src/components/conversation/ConversationPanel',
  busStream: '@src/components/automations/BusStream',
  sourceFiles: '@src/components/data-sources/SourceFiles',
} as const;

type ImportKey = keyof typeof PRELOAD_MODULES;

afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('preloadDockModules for stream_inbox, agent, and data-sources routes', () => {
  async function expectPreloaded(url: string, expected: ImportKey[]) {
    vi.resetModules();
    const loaded = new Set<ImportKey>();
    for (const [key, spec] of Object.entries(PRELOAD_MODULES) as [ImportKey, string][]) {
      vi.doMock(spec, () => {
        loaded.add(key);
        return {};
      });
    }
    const { preloadDockModules } = await import('@src/routes/loaders/preload-dock-modules');
    preloadDockModules(new URL(url));
    await vi.waitFor(() => {
      for (const key of expected) {
        expect(loaded.has(key), `${url} should preload ${key}`).toBe(true);
      }
    });
    expect([...loaded].sort()).toEqual([...expected].sort());
  }

  it('preloads StreamInboxView for /dock/stream_inbox', async () => {
    await expectPreloaded('http://localhost:4097/dock/stream_inbox', ['streamInbox']);
  });

  it('preloads AgentStreamInboxView and StreamInboxView for /dock/agent/<id>/stream_inbox', async () => {
    await expectPreloaded('http://localhost:4097/dock/agent/agent-1/stream_inbox', ['agentStreamInbox', 'streamInbox']);
  });

  it('preloads only DataSourcesView for /dock/data-sources', async () => {
    await expectPreloaded('http://localhost:4097/dock/data-sources', ['dataSourcesView']);
  });

  it('preloads DataSourcesView and DataSourcePage without tab views for /dock/data-sources/<id>/settings', async () => {
    await expectPreloaded(
      'http://localhost:4097/dock/data-sources/11111111-1111-4111-8111-111111111111/settings',
      ['dataSourcesView', 'dataSourcePage'],
    );
  });

  it('preloads tab-specific subviews on /messages, /messages/<conv>, /events, /files, /drivers, and /channels', async () => {
    await expectPreloaded(
      'http://localhost:4097/dock/data-sources/11111111-1111-4111-8111-111111111111/messages',
      ['dataSourcesView', 'dataSourcePage', 'streamInbox'],
    );
    await expectPreloaded(
      'http://localhost:4097/dock/data-sources/11111111-1111-4111-8111-111111111111/messages/22222222-2222-4222-8222-222222222222',
      ['dataSourcesView', 'dataSourcePage', 'conversationPanel'],
    );
    await expectPreloaded(
      'http://localhost:4097/dock/data-sources/11111111-1111-4111-8111-111111111111/events',
      ['dataSourcesView', 'dataSourcePage', 'busStream'],
    );
    await expectPreloaded(
      'http://localhost:4097/dock/data-sources/11111111-1111-4111-8111-111111111111/files/sub',
      ['dataSourcesView', 'dataSourcePage', 'sourceFiles'],
    );
    await expectPreloaded('http://localhost:4097/dock/data-sources/drivers', ['dataSourcesView', 'dataDriversView']);
    await expectPreloaded('http://localhost:4097/dock/data-sources/channels', [
      'dataSourcesView',
      'messageChannelsList',
    ]);
  });

  it('ignores unrelated routes without loading data-sources or stream_inbox chunks', async () => {
    await expectPreloaded('http://localhost:4097/dock/settings', []);
  });
});

describe('DataSourceDialog closed-state place lookup guard', () => {
  it('does not fetch /api/v1/data_source/place while closed, and fetches once opened', async () => {
    vi.useFakeTimers();
    hoisted.project = new Project({ id: '44444444-4444-4444-8444-444444444444', name: 'acme' } as never);
    hoisted.specs = [new DataDriver({ name: 'rss', title: 'RSS', sends: false, listed: true } as never)];
    const getSpy = vi.spyOn(apiClient, 'get').mockResolvedValue({ path: '/tmp/rss', folder: 'rss' } as never);
    const owner = new TypeId(User.type, '33333333-3333-4333-8333-333333333333');

    const { rerender } = render(
      <TooltipProvider>
        <DataSourceDialog open={false} onOpenChange={vi.fn()} owner={owner} />
      </TooltipProvider>,
    );

    await act(async () => {
      vi.advanceTimersByTime(500);
    });
    expect(getSpy).not.toHaveBeenCalled();

    rerender(
      <TooltipProvider>
        <DataSourceDialog open onOpenChange={vi.fn()} owner={owner} />
      </TooltipProvider>,
    );

    await act(async () => {
      vi.advanceTimersByTime(500);
    });
    expect(getSpy).toHaveBeenCalledWith(expect.stringMatching(/^\/api\/v1\/data_source\/place\?/));
  });
});
