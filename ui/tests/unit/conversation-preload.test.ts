/**
 * Conversation (`/dock/conversation/...`) and stream inbox (`/dock/stream_inbox`)
 * routes preload their lazy view chunks during `loadAgentApp` so they overlap
 * with cold `initSdk` bootstrap instead of stalling after `setupTabAndAdopt`.
 */
import { describe, expect, it, vi } from 'vitest';

const mocks = vi.hoisted(() => ({
  conversationImports: 0,
  streamInboxImports: 0,
  tagGraphImports: 0,
}));

// `_settle-imports.ts` turns the preload off for this tier; this file tests the real one.
vi.unmock('@src/routes/loaders/preload-dock-modules');

vi.mock('@src/components/conversation', () => {
  mocks.conversationImports += 1;
  return { ConversationRoute: () => null };
});
vi.mock('@src/components/stream-inbox-view/StreamInboxView', () => {
  mocks.streamInboxImports += 1;
  return { StreamInboxView: () => null };
});
vi.mock('@src/components/graph-view/TagGraphView', () => {
  mocks.tagGraphImports += 1;
  return { TagGraphView: () => null };
});

const { preloadDockModules } = await import('@src/routes/loaders/preload-dock-modules');

// flowpad:capsule tag
// version: 1
// data:
//   tags:
//     breadcrumb.test.conversation_preload.rules: FAILING? read this tag's rules before
//       editing
// flowpad:endcapsule tag
describe('conversation and stream_inbox route preloading', () => {
  it('preloads ConversationRoute on /dock/conversation routes without loading unrelated views', async () => {
    preloadDockModules(new URL('http://localhost:5029/dock/conversation/conv-123'));

    await vi.waitFor(() => {
      expect(mocks.conversationImports).toBe(1);
    });
    expect(mocks.streamInboxImports).toBe(0);
    expect(mocks.tagGraphImports).toBe(0);
  });

  it('preloads StreamInboxView on /dock/stream_inbox routes without loading unrelated views', async () => {
    preloadDockModules(new URL('http://localhost:5029/dock/stream_inbox'));

    await vi.waitFor(() => {
      expect(mocks.streamInboxImports).toBe(1);
    });
    expect(mocks.tagGraphImports).toBe(0);
  });
});
