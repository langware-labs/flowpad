/**
 * Opening a worker that runs in a HIDDEN project (the Flowpad Assistant, where
 * `flow diagnose` runs) must show its terminal. The project setter refuses a
 * hidden project, so the current project stays null; TabbedTerminal then
 * counted no tabs "in scope" and drew the empty ProjectHome landing ("New +")
 * over the worker's live terminal.
 */
import { type PropsWithChildren } from 'react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, cleanup, render } from '@testing-library/react';
import { MemoryRouter } from 'react-router';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import {
  AgenticProcess,
  connectionManager,
  ContextEntitiesEnum,
  dataContext,
  Project,
  Shell,
  Tab,
  tabManager,
  TypeId,
} from '@sdk';
import { DockPointer } from '@src/navigation/DockPointer';
import { ViewType } from '@src/types/ViewType';

const ASSISTANT_ID = 'd1be9cda-9724-4af0-b12f-a4294fd6988d';
const PROC = 'd8b1bdb4-d742-4c10-99b3-6e9d82ba21ce';
const SHELL = '76688a8a-fa35-4d3b-a5be-d6fc8d432d7e';
const TAB = '6fe6a58f-10ce-4e41-ae3e-8676067d9b43';
const dock = new DockPointer(ViewType.SHELL, `agentic_process-${PROC}`);

vi.mock('@src/navigation/useDockNavigation', async (importOriginal) => ({
  ...(await importOriginal<object>()),
  useDockNavigation: () => ({ currentDock: dock, navigation: { openDock: vi.fn() } }),
  useCurrentDock: () => dock,
}));

import TabbedTerminal from '@src/components/terminal/TabbedTerminal';
import { TerminalPool } from '@src/components/terminal/TerminalPool';
import { terminalPool } from '@src/components/terminal/terminal-pool';

const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
const Wrap = ({ children }: PropsWithChildren) => (
  <MemoryRouter>
    <QueryClientProvider client={queryClient}>
      {children}
      <TerminalPool />
    </QueryClientProvider>
  </MemoryRouter>
);

beforeEach(() => {
  new Project({ id: ASSISTANT_ID, name: 'Flowpad Assistant', hidden: true } as never);
  new AgenticProcess({
    id: PROC,
    shell_id: SHELL,
    project_id: ASSISTANT_ID,
    status: 'running',
    visible: true,
    pty_mode: true,
  } as never);
  new Shell({ id: SHELL, project_id: ASSISTANT_ID } as never);
  vi.spyOn(connectionManager, 'waitForConnected').mockResolvedValue(undefined as never);
  vi.spyOn(AgenticProcess.prototype, 'start').mockResolvedValue(true as never);
  tabManager.adoptGlobal([
    new Tab({
      id: TAB,
      pointer: dock.toJSON(),
      target_type: 'agentic_process',
      target_id: PROC,
      project_id: ASSISTANT_ID,
      last_active_at: 1_000,
      visible: true,
    } as never),
  ]);
});

afterEach(() => {
  cleanup();
  tabManager.resetForTests();
  terminalPool.resetForTests();
  vi.restoreAllMocks();
});

it('a worker in a hidden project shows its terminal, not the empty project landing', async () => {
  // The loader's project write for the worker's scope — refused for a hidden project.
  await dataContext.setContextEntityTypeId(
    ContextEntitiesEnum.CurrentProjectTypeId,
    new TypeId(Project.type, ASSISTANT_ID),
  );
  expect(dataContext.project, 'hidden project never becomes current').toBeNull();

  const view = render(
    <Wrap>
      <TabbedTerminal />
    </Wrap>,
  );
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
  });

  const slot = view.container.querySelector('[data-testid="terminal-slot"]')!;
  expect(slot.childElementCount, 'worker panel adopted into the slot').toBe(1);
  expect(
    view.container.querySelector('[data-testid="project-home-new"]'),
    'empty "New" landing drawn over the worker terminal',
  ).toBeNull();
});
