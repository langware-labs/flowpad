/**
 * The project list's search line: any project on this machine, from every workspace, opened with
 * Enter. With no text the list is what it was, and the disk scan behind "every project" never runs.
 */
import { ProjectQuickOpen, rankProjects } from '@src/components/terminal/project-quick-open';
import type { ProjectListMenu } from '@src/components/terminal/project-list-menu';
import type { ProjectListItem } from '@sdk';
import { render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({
  projects: [] as unknown[],
  loading: false,
  known: [] as unknown[],
  listArgs: vi.fn(),
  open: vi.fn(),
  openExisting: vi.fn(),
}));
vi.mock('@src/components/open-project-component/use-project-list-source', () => ({
  useProjectListSource: (args: unknown) => {
    h.listArgs(args);
    return { projects: h.projects, isLoading: h.loading, hub: false };
  },
}));
vi.mock('@src/components/open-project-component/use-open-project', () => ({
  useProjectOpener: () => ({ ensureProjectAndSetContext: h.open, openExistingProject: h.openExisting }),
}));
vi.mock('@src/hooks/use-projects', () => ({ useProjects: () => ({ projects: h.known }) }));
vi.mock('@src/hooks/use-preference', () => ({ usePreference: () => [false] }));

const project = (name: string, cwd: string | null, last_active_at = 0): ProjectListItem => ({
  id: name,
  name,
  encoded_name: '',
  cwd,
  session_count: 0,
  modified_at: null,
  last_active_at,
});

const menu = { currentProjectId: 'here', setOpen: vi.fn(), closeForNavigation: vi.fn() };
const renderSearch = () =>
  render(
    <ProjectQuickOpen menu={menu as unknown as ProjectListMenu}>
      <div>open projects</div>
    </ProjectQuickOpen>,
  );

beforeEach(() => {
  vi.clearAllMocks();
  Element.prototype.scrollIntoView = vi.fn(); // jsdom has none; the command list calls it
  h.open.mockResolvedValue(undefined);
  h.loading = false;
  h.known = [];
  h.projects = [project('site', '/client-x/site'), project('here', '/work/here'), project('no-folder', null)];
});

describe('rankProjects', () => {
  it('puts a name match before a path match, then the most recently used', () => {
    const rows = [
      project('notes', '/flow/notes', 9),
      project('my-flow', '/a/my-flow', 8),
      project('flow-old', '/a/flow-old', 1),
      project('flow-new', '/a/flow-new', 2),
      project('other', '/a/other', 9),
    ];
    expect(rankProjects(rows, 'flow').map((p) => p.name)).toEqual(['flow-new', 'flow-old', 'my-flow', 'notes']);
  });
});

describe('the project list search', () => {
  it('is focused, and leaves the list alone until something is typed', () => {
    renderSearch();
    expect(document.activeElement).toBe(screen.getByTestId('project-quick-open-input'));
    expect(screen.queryByText('open projects')).not.toBeNull();
    expect(h.listArgs).not.toHaveBeenCalled();
  });

  it('finds a project of any workspace and opens it with Enter', async () => {
    renderSearch();
    await userEvent.keyboard('site');
    expect(screen.queryByText('open projects')).toBeNull();
    // Naming no workspace is what makes it every workspace.
    expect(h.listArgs.mock.calls[0][0]).not.toHaveProperty('workspace');

    await userEvent.keyboard('{Enter}');
    expect(h.open).toHaveBeenCalledWith('/client-x/site');
    await waitFor(() => expect(menu.closeForNavigation).toHaveBeenCalled());
  });

  it('finds the projects in memory while the disk scan runs, and keeps them when it answers', async () => {
    const known = { id: 'k', displayName: 'known-site', fs_storage_mount_path: '/client-x/known-site' };
    const mock = { id: 'm', displayName: 'mock-site', fs_storage_mount_path: '/tmp/mock-site', scratch: true };
    const scanned = h.projects;
    h.known = [known, mock];
    h.projects = [];
    h.loading = true;
    renderSearch();
    await userEvent.keyboard('sit');
    expect(screen.queryByText('Loading…')).not.toBeNull();
    expect(screen.queryByText('known-site')).not.toBeNull();
    expect(screen.queryByText('mock-site')).toBeNull();

    h.projects = scanned;
    h.loading = false;
    await userEvent.keyboard('e');
    expect(screen.queryByText('site')).not.toBeNull();
    await userEvent.click(screen.getByText('known-site'));
    expect(h.openExisting).toHaveBeenCalledWith(known);
    expect(h.open).not.toHaveBeenCalled();
  });

  it('only closes for the project already shown, and offers none it cannot open', async () => {
    renderSearch();
    await userEvent.keyboard('here{Enter}');
    expect(menu.setOpen).toHaveBeenCalledWith(false);
    expect(h.open).not.toHaveBeenCalled();

    await userEvent.clear(screen.getByTestId('project-quick-open-input'));
    await userEvent.keyboard('no-folder');
    expect(screen.queryByText('No matches')).not.toBeNull();
  });

  it('stays open and says why when a project fails to open', async () => {
    h.open.mockRejectedValue(new Error('The folder is gone'));
    renderSearch();
    await userEvent.keyboard('site{Enter}');
    expect((await screen.findByRole('alert')).textContent).toBe('The folder is gone');
    expect(menu.closeForNavigation).not.toHaveBeenCalled();
  });
});
