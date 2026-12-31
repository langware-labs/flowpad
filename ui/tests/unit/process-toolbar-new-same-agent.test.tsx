/**
 * FLOWPAD-2467 — + New on an agent's session starts the SAME agent, Vibe open or closed.
 *
 * The bar's New has two handlers: a Vibe workspace passes its own (`useNewBuild`), a session's own
 * tab uses the bar's. Both are driven here by a click on the real toolbar; only the backend calls
 * (`Agent.use`, the process read, the plain-chat create) are stood in for.
 */
import { Agent, AgenticProcess, SessionStatus } from '@sdk';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const AGENT_ID = 'a9e17c1e-0000-4000-8000-000000000001';
const PROJECT_ID = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb';
const NEW_ID = 'cccccccc-cccc-4ccc-8ccc-cccccccccccc';

const h = vi.hoisted(() => ({
  openShellProcess: vi.fn(async () => null),
  enterVibe: vi.fn(async () => {}),
  embedVibe: vi.fn(async () => {}),
  createVibe: vi.fn(async () => {}),
  openPlainChat: vi.fn(async () => null),
}));

vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openShellProcess: h.openShellProcess, enterVibe: h.enterVibe } }),
  useCurrentDock: () => null,
}));
vi.mock('@src/contexts/agent-context', () => ({ useAgentContext: () => ({ project: { id: PROJECT_ID } }) }));
vi.mock('@src/pages/flow-page/use-start-vibe-session', () => ({
  embedVibeSubagent: h.embedVibe,
  createVibeProcessForProject: h.createVibe,
}));
vi.mock('@src/navigation/open-new-chat', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@src/navigation/open-new-chat')>()),
  openNewChat: h.openPlainChat,
  openNewChatOrExplain: h.openPlainChat,
}));
vi.mock('@src/components/terminal/interactive-terminal/SessionAnchor', () => ({ SessionAnchor: () => null }));

import { ProcessToolbar } from '@src/components/terminal/interactive-terminal/ProcessToolbar';
import { useNewBuild } from '@src/pages/flow-page/use-new-build';

const session = (target: string) =>
  new AgenticProcess({
    id: 'dddddddd-dddd-4ddd-8ddd-dddddddddddd',
    name: 'Session',
    worker_type: 'claude_code',
    status: SessionStatus.READY,
    project_id: PROJECT_ID,
    target_typeid_str: target,
  } as never);

function Bar({ process, vibe }: { process: AgenticProcess; vibe: boolean }) {
  const [pending, setPending] = React.useState(false);
  const onNew = useNewBuild(process, pending, setPending);
  return (
    <ProcessToolbar
      process={process}
      traceFilters={{} as never}
      onTraceFiltersChange={() => {}}
      colVis={{} as never}
      onColVisChange={() => {}}
      workspace={vibe ? { terminal: false, onNew, newPending: pending } : null}
    />
  );
}

const clickNew = async (process: AgenticProcess, vibe: boolean) => {
  render(<Bar process={process} vibe={vibe} />, {
    wrapper: ({ children }) => <QueryClientProvider client={new QueryClient()}>{children}</QueryClientProvider>,
  });
  await userEvent.click(screen.getByTestId('entity-execution-new'));
};

let use: ReturnType<typeof vi.spyOn>;

beforeEach(() => {
  const agent = new Agent({ id: AGENT_ID, name: 'developer' } as never);
  use = vi.spyOn(agent, 'use').mockResolvedValue({ process_id: NEW_ID } as never);
  vi.spyOn(Agent, 'getById').mockResolvedValue(agent as never);
  const created = new AgenticProcess({ id: NEW_ID } as never);
  vi.spyOn(created, 'drainQueue').mockResolvedValue();
  vi.spyOn(created, 'watch').mockResolvedValue(undefined as never);
  vi.spyOn(AgenticProcess, 'getById').mockResolvedValue(created as never);
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  Object.values(h).forEach((mock) => mock.mockClear());
});

describe("+ New on an agent's session", () => {
  it.each([
    ['closed', false],
    ['open', true],
  ])('Vibe %s: a new session of the same agent, the vibe persona under it', async (_name, vibe) => {
    await clickNew(session(`agent-${AGENT_ID}`), vibe);

    await waitFor(() => expect(use).toHaveBeenCalledWith(PROJECT_ID, true, undefined));
    await waitFor(() =>
      expect(h.embedVibe).toHaveBeenCalledWith(expect.objectContaining({ id: NEW_ID }), { asPersona: false }),
    );
    // Each opens on the layout the click was made in.
    if (vibe) await waitFor(() => expect(h.enterVibe).toHaveBeenCalledWith({ processId: NEW_ID }));
    else await waitFor(() => expect(h.openShellProcess).toHaveBeenCalledWith(NEW_ID, { viewMode: 'advanced' }));
    expect(h.openPlainChat).not.toHaveBeenCalled();
    expect(h.createVibe).not.toHaveBeenCalled();
  });

  it('a session of no agent still opens a plain chat with its harness', async () => {
    await clickNew(session(`project-${PROJECT_ID}`), false);

    await waitFor(() =>
      expect(h.openPlainChat).toHaveBeenCalledWith(expect.anything(), {
        workerType: 'claude_code',
        projectId: PROJECT_ID,
      }),
    );
    expect(use).not.toHaveBeenCalled();
  });
});
