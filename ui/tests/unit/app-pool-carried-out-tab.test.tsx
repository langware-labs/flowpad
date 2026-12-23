/**
 * An app tab that was opened inside a Vibe session and came out to the top level when that session
 * closed keeps the row it was minted with (`<hash>|@<host>`), while its dock — the address its chip
 * opens — has no host. The pool keeps a view only while its tab is open, so it must recognise that
 * row as the open tab of the dock on screen; otherwise the view is dropped as it mounts and the tab
 * shows nothing.
 */
import '@testing-library/jest-dom/vitest';
import { act, cleanup, render } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

// The view's content is not under test (it needs a backend); what is: whether the pool keeps it.
vi.mock('@src/pages/flow-page/app-display-viewer', () => ({
  AppDisplayViewer: () => <p data-testid="app-view" />,
}));

const { tabManager } = await import('@sdk');
const { AppPool } = await import('@src/components/app-pool/AppPool');
const { AppSlot } = await import('@src/components/app-pool/AppSlot');
const { appViewKey } = await import('@src/components/app-pool/app-view-key');
const { appPool } = await import('@src/components/terminal/terminal-pool');
const { tryParseDock } = await import('@src/navigation/try-parse-dock');

const APP_ID = 'c72ef123-0bd8-5fb6-8e97-6db5181ac920';
const APP = `micro_app-${APP_ID}`;
const HOST = 'agentic_process-85e3f0ac-535c-48cf-90e3-7e27dd1dabd2';
const PROJECT = '2a1e40da-9221-4ea4-82f3-18a0928a4654';

afterEach(() => {
  cleanup();
  appPool.resetForTests();
  tabManager.resetForTests();
});

it('keeps the view of an app tab that came out of a closed Vibe session', () => {
  tabManager.adoptGlobal([
    {
      id: '6d580520-b0d8-54da-bd90-43fb7f272f72',
      pointer: JSON.stringify({
        viewType: 'app',
        pointer: APP,
        options: {},
        tabHash: `app|${APP}|@${HOST}`,
        presentedIn: PROJECT,
      }),
      target_type: 'micro_app',
      target_id: APP_ID,
      project_id: PROJECT,
      name: 'Markdown sync per project',
      icon_key: 'micro_app',
      worktree: false,
      tab_order: 89,
      last_active_at: null,
      status: 'running',
      is_disabled: false,
    },
  ]);
  // The dock the tab's chip opens.
  const dock = tryParseDock(`/dock/app/${APP}`)!;

  act(() => {
    render(
      <>
        <AppPool />
        <AppSlot
          viewKey={appViewKey(dock.hostProcessId, dock.targetTypeId!.toString())}
          tabHash={dock.tabHash ?? ''}
          viewer={{ artifactId: null, microAppId: APP_ID }}
        />
      </>,
    );
  });

  expect(document.querySelector('[data-testid="app-slot"] [data-testid="app-view"]')).not.toBeNull();
});
