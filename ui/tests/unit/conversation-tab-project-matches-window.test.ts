/**
 * The project the window ends up in after a conversation's route loader ran: the one
 * the URL names, else the conversation's own, else the one its tab is filed under
 * (`resolveTabProject`). The strip shows only the window's project, so a mismatch is an
 * open conversation with no tab on screen.
 */
import {
  ContextEntitiesEnum,
  Conversation,
  dataContext,
  dataManager,
  Project,
  resolveTabProject,
  Tab,
  tabManager,
  Task,
  TypeId,
} from '@sdk';
import { DockPointer } from '@src/navigation/DockPointer';
import { projectScope } from '@sdk/utils/scope-filter';
import { loadDockPointer } from '@src/routes/loaders/load-dock-pointer';
import { ViewType } from '@src/types/ViewType';
import { afterEach, expect, it, vi } from 'vitest';

const ACTIVE = '55555555-5555-4555-8555-555555555555';
const FILED = '11111111-1111-4111-8111-111111111111';
const CONV = '77e82071-ae2e-4478-b9f0-7bf2e6d96e93';
const TASK = '99999999-9999-4999-8999-999999999999';
const DOCK = DockPointer.forConversation(CONV);
const DOCK_IN_ACTIVE = DOCK.withScopeFilter(projectScope(ACTIVE));

afterEach(() => vi.restoreAllMocks());

const conversationOf = (project_id: string | null, task?: { project_id: string; project_root: string }) => ({
  typeId: new TypeId(Conversation.type, CONV),
  project_id,
  task,
  firstContextOfType: () => (task ? new TypeId(Task.type, TASK) : null),
});

/** Open `dock` from a window in ACTIVE; returns the project the window ends in. */
async function openFromActive(
  dock: DockPointer,
  conv: ReturnType<typeof conversationOf>,
  tabs: Tab[] = [],
): Promise<string | null> {
  let windowProject: string | null = ACTIVE;
  vi.spyOn(dataManager, 'getByTypeId').mockImplementation((typeId) => {
    if (typeId.type === Conversation.type) return Promise.resolve(conv as never);
    return Promise.resolve((typeId.type === Task.type ? conv.task : { id: typeId.id }) as never);
  });
  vi.spyOn(tabManager, 'getSnapshot').mockReturnValue(tabs);
  vi.spyOn(dataContext, 'setActiveEntityTypeId').mockResolvedValue(undefined as never);
  vi.spyOn(dataContext, 'setContextEntityTypeId').mockImplementation((key, typeId) => {
    if (key === ContextEntitiesEnum.CurrentProjectTypeId) windowProject = typeId?.id ?? null;
    return Promise.resolve();
  });
  vi.spyOn(dataContext, 'getContextEntity').mockImplementation((key) =>
    key === ContextEntitiesEnum.CurrentProjectTypeId && windowProject ? ({ id: windowProject } as Project) : null,
  );

  await loadDockPointer(dock, { requestPath: '/' });
  return windowProject;
}

it('a conversation with no project: its tab is in the project the window shows', async () => {
  const conv = conversationOf(null);
  const windowProject = await openFromActive(DOCK, conv);
  expect(await resolveTabProject(DOCK, conv as never)).toBe(windowProject);
});

it('an unmapped conversation whose tab is filed under a project keeps the window there', async () => {
  const filed = new Tab({ pointer: DOCK.toJSON() ?? '', project_id: FILED });
  expect(await openFromActive(DOCK, conversationOf(null), [filed])).toBe(FILED);
});

it('a conversation of another project switches the window only when the URL names no project', async () => {
  const conv = conversationOf(FILED);
  expect(await openFromActive(DOCK_IN_ACTIVE, conv)).toBe(ACTIVE);
  expect(await openFromActive(new DockPointer(ViewType.PROJECT, `${ACTIVE}/conversation/${CONV}`), conv)).toBe(ACTIVE);
  expect(await openFromActive(DOCK, conv)).toBe(FILED);
});

it('with a project in the URL, only a task of that project sets the workdir', async () => {
  const setWorkdir = vi.spyOn(dataContext, 'setWorkdir').mockReturnValue(undefined);
  await openFromActive(DOCK_IN_ACTIVE, conversationOf(null, { project_id: FILED, project_root: '/filed' }));
  expect(setWorkdir).not.toHaveBeenCalled();
  await openFromActive(DOCK_IN_ACTIVE, conversationOf(null, { project_id: ACTIVE, project_root: '/active' }));
  expect(setWorkdir).toHaveBeenCalledWith('/active');
});
