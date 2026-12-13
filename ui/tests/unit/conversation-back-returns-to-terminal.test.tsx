/**
 * Back from a conversation of ANOTHER project returns to the terminal it was opened from.
 *
 * The 2026-12-03 repro: on a terminal of project P, open a conversation filed under
 * project Q (the top bar's "Asked of you" row), press Back. The terminal's loader makes
 * P the active project again, and the conversation still on screen reads that as "the
 * user picked another project" (`useProjectMappingSync`) and pushes P's home over the
 * terminal.
 *
 * Real router, real dock loader, real hook, real `dataContext`; the backend is the
 * dock-loader harness's recorded `apiClient`.
 */
import { ComputeNode, Conversation, dataContext, Project, Shell, tabManager } from '@sdk';
import { render, waitFor } from '@testing-library/react';
import React from 'react';
import { createMemoryRouter, RouterProvider, useParams } from 'react-router';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';

vi.mock('@sdk', async (orig) => ({ ...(await orig<typeof import('@sdk')>()), initSdk: vi.fn(async () => {}) }));

import { useProjectMappingSync } from '@src/components/conversation/useProjectMappingSync';
import { loadAgentApp } from '@src/routes/loaders/main-loader';
import { resetTabContentLifecycleForTests } from '@src/tabs/tab-content-lifecycle';
import { fakeTabStore, recordRequests, seedBootstrap, type RecordedRequest } from '../utils/dock-loader-harness';

const P = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
const Q = '12121212-1212-4212-8212-121212121212';
const CN = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb';
const SHELL = 'cccccccc-cccc-4ccc-8ccc-cccccccccccc';
const CONV = '99999999-9999-4999-8999-999999999999';

const TERMINAL_URL = `/dock/shell/shell-${SHELL}`;
const CONVERSATION_URL = `/dock/conversation/${CONV}`;

const projectList = (req: RecordedRequest) =>
  req.method === 'GET' && req.path === '/graph/project'
    ? [
        { type: 'project', id: P, name: 'p', fs_storage_mount_path: '/w/p' },
        { type: 'project', id: Q, name: 'q', fs_storage_mount_path: '/w/q' },
      ]
    : undefined;
const emptyProjectMapping = (req: RecordedRequest) => (req.path.includes('project-mapping') ? { mapping: {} } : undefined);

let conversation: Conversation;

/** The dock's view: a conversation mounts the hook its real view mounts. */
function DockView() {
  const { viewType } = useParams();
  return viewType === 'conversation' ? <ConversationView /> : <div data-testid={`view-${viewType}`} />;
}
function ConversationView() {
  useProjectMappingSync(null, conversation);
  return <div data-testid="view-conversation" />;
}

beforeEach(() => {
  seedBootstrap({ default_compute_node: { type: ComputeNode.type, id: CN } });
  new Project({ id: P, name: 'p', fs_storage_mount_path: '/w/p' } as never).markAsExpanded();
  new Project({ id: Q, name: 'q', fs_storage_mount_path: '/w/q' } as never).markAsExpanded();
  new ComputeNode({ id: CN, name: 'local' } as never).markAsExpanded();
  new Shell({ id: SHELL, project_id: P, workdir: '/w/p' } as never).markAsExpanded();
  conversation = new Conversation({ id: CONV, project_id: Q } as never);
  conversation.markAsExpanded();
  recordRequests([fakeTabStore(), projectList, emptyProjectMapping]);
});

afterEach(() => {
  vi.restoreAllMocks();
  tabManager.resetForTests();
  resetTabContentLifecycleForTests();
});

it('Back from a conversation of another project lands on the terminal, not on project home', async () => {
  const router = createMemoryRouter(
    [{ path: '/:layout/:viewType/*', loader: loadAgentApp, element: <DockView />, hydrateFallbackElement: <div /> }],
    { initialEntries: [TERMINAL_URL] },
  );
  const { findByTestId, queryByTestId } = render(<RouterProvider router={router} />);
  await findByTestId('view-shell');
  expect(dataContext.project?.id).toBe(P);

  await router.navigate(CONVERSATION_URL);
  await findByTestId('view-conversation');
  // The conversation's own project is the active one while it is open.
  await waitFor(() => expect(dataContext.project?.id).toBe(Q));

  await router.navigate(-1);
  // The terminal's loader has run (P is active again) and the router has settled.
  await waitFor(() => expect(dataContext.project?.id).toBe(P));
  await waitFor(() => expect(router.state.navigation.state).toBe('idle'));

  expect(router.state.location.pathname).toBe(TERMINAL_URL);
  expect(queryByTestId('view-shell')).not.toBeNull();
});
