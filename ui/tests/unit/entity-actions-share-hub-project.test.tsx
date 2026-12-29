/**
 * On the hub, Share on a project said "Project not published — publish it to the cloud
 * first": a hub project row carries no `remote` flag, but on the hub every project IS
 * its hub row. Share there opens the share dialog, never the publish popup.
 *
 * An agent is files of its project, so Share on one shares the project; an agent in no project is shared on its own.
 */
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({ hub: false, projectId: null as string | null, inRepo: false }));

vi.mock('@src/navigation/hub-runtime', () => ({ isHubOnly: () => h.hub }));
vi.mock('@src/hooks/entity-hooks', () => ({
  useEntity: (typeId: { type: string; id: string } | null) => ({
    data: typeId
      ? {
          id: typeId.id,
          name: 'Course',
          project_id: h.projectId,
          ...(h.inRepo ? { git_origin: { kind: 'hub_repo', repo: `repo-of-${typeId.id}` } } : {}),
        }
      : undefined,
  }),
}));
vi.mock('@src/components/assets/editor/agent-profile/ShareAgentDialog', () => ({
  ShareAgentDialog: ({ project }: { project: { id: string } }) => (
    <div data-testid="share-agent-dialog">{project.id}</div>
  ),
}));
vi.mock('@src/hooks/use-entity-share', () => ({ useEntityShare: () => ({ canShare: true, isAgenticProcess: false }) }));
vi.mock('@src/hooks/share-sources', () => ({
  agenticProcessShareSource: vi.fn(),
  genericEntityShareSource: vi.fn(),
  projectShareSource: vi.fn(),
}));
vi.mock('@src/components/favorites/FavoriteStar', () => ({ FavoriteStar: () => null }));
vi.mock('@src/components/entity-actions/CloudAssetPublishButton', () => ({ CloudAssetPublishButton: () => null }));
vi.mock('@src/components/share-to-conversation/ShareToConversationDialog', () => ({
  ShareToConversationDialog: () => <div data-testid="share-dialog" />,
}));
vi.mock('@src/components/project-home/PublishProjectDialog', () => ({
  PublishProjectDialog: ({ open }: { open: boolean }) => (open ? <div data-testid="publish-dialog" /> : null),
}));

import { dataContext, Project, RuntimeKind, TypeId } from '@sdk';
import { EntityActionsToolbar } from '@src/components/entity-actions/EntityActionsToolbar';
import { TooltipProvider } from '@src/components/ui/tooltip';

const typeId = new TypeId(Project.type, '11111111-1111-4111-8111-111111111111');

afterEach(() => {
  cleanup();
  h.inRepo = false;
  dataContext.bootstrapInfo = null as never;
});

describe('Share on an unpublished-looking project', () => {
  it('opens the share dialog on the hub', () => {
    h.hub = true;
    render(
      <TooltipProvider>
        <EntityActionsToolbar typeId={typeId} favoriteTitle="Course" />
      </TooltipProvider>,
    );

    fireEvent.click(screen.getByTestId('entity-actions-share'));

    expect(screen.queryByTestId('publish-dialog')).toBeNull();
    expect(screen.getByTestId('share-dialog')).toBeTruthy();
  });

  it('asks to publish first on a local backend', () => {
    h.hub = false;
    render(
      <TooltipProvider>
        <EntityActionsToolbar typeId={typeId} favoriteTitle="Course" />
      </TooltipProvider>,
    );

    fireEvent.click(screen.getByTestId('entity-actions-share'));

    expect(screen.getByTestId('publish-dialog')).toBeTruthy();
  });
});

describe('Share on an agent', () => {
  it.each([
    ['shares its project', typeId.id, 'share-agent-dialog'],
    ['shares the agent alone when it is in none', null, 'share-dialog'],
  ])('%s', (_name, projectId, dialog) => {
    h.projectId = projectId;
    render(
      <TooltipProvider>
        <EntityActionsToolbar typeId={new TypeId('agent', typeId.id)} favoriteTitle="Monitoring" />
      </TooltipProvider>,
    );

    fireEvent.click(screen.getByTestId('entity-actions-share'));

    expect(screen.getByTestId(dialog)).toBeTruthy();
  });

  it("on the hub, never shares the previous agent's project while the next one's is being found", async () => {
    const [A, B] = ['22222222-2222-4222-8222-222222222222', '33333333-3333-4333-8333-333333333333'];
    const PROJECT_B = '44444444-4444-4444-8444-444444444444';
    h.projectId = null;
    h.inRepo = true;
    dataContext.bootstrapInfo = { runtime: { kind: RuntimeKind.HUB } } as never;
    const answers = new Map<string, (project: Project) => void>();
    vi.spyOn(Project, 'forHostedRepo').mockImplementation((repo) => new Promise((done) => answers.set(repo, done)));
    const answer = (agent: string, project: string) =>
      act(() => Promise.resolve(answers.get(`repo-of-${agent}`)?.({ id: project } as Project)));
    const toolbar = (agent: string) => (
      <TooltipProvider>
        <EntityActionsToolbar typeId={new TypeId('agent', agent)} favoriteTitle="Monitoring" />
      </TooltipProvider>
    );
    const share = () => screen.getByTestId<HTMLButtonElement>('entity-actions-share');
    const { rerender } = render(toolbar(A));
    expect(share().disabled).toBe(true);
    await answer(A, typeId.id);
    await waitFor(() => expect(share().disabled).toBe(false));

    rerender(toolbar(B));
    expect(share().disabled).toBe(true);
    await answer(B, PROJECT_B);
    await waitFor(() => expect(share().disabled).toBe(false));
    fireEvent.click(share());

    expect(screen.getByTestId('share-agent-dialog').textContent).toBe(PROJECT_B);
  });
});
