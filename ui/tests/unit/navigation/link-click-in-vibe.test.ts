/**
 * A link clicked in a Vibe chat goes through the `flow show` channel. The Display takes what it
 * can hold; a project or another session never goes inside a workspace, so the click opens it.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AgenticProcess, type ShowTarget } from '@sdk';
import { DockPointer } from '@src/navigation/DockPointer';
import { NavigationActions } from '@src/navigation/NavigationActions';
import { SeveralFiles } from '@src/navigation/NavigationError';
import { notify } from '@src/notifications/notify';
import { ViewType } from '@src/types/ViewType';

const PROJECT = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
const PROC = 'dddddddd-dddd-4ddd-8ddd-dddddddddddd';
const OTHER = 'agentic_process-bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb';

/** Click `link`, which the backend resolves to `target`: what was shown, and where the page went. */
async function clickInVibe(link: string, target: ShowTarget): Promise<{ shown: unknown[]; paths: string[] }> {
  const process = new AgenticProcess({ id: PROC, visible: true } as never);
  const show = vi.spyOn(process, 'show').mockResolvedValue();
  vi.spyOn(process, 'resolveDisplayTarget').mockResolvedValue(target);
  const navigate = vi.fn();
  await new NavigationActions(navigate).showLinkInDisplay(link, process);
  return {
    shown: show.mock.calls.map(([shown]) => shown),
    paths: navigate.mock.calls.map(([url]) => new URL(String(url), window.location.origin).pathname),
  };
}

beforeEach(() => {
  NavigationActions.resetPendingNavigationForTests();
  window.history.pushState({}, '', `/dock/vibe/agentic_process-${PROC}`);
});

afterEach(() => vi.restoreAllMocks());

describe('a link clicked in a Vibe chat', () => {
  it('opens a project on its own page', async () => {
    const link = `project-${PROJECT}`;
    const { shown, paths } = await clickInVibe(link, { kind: 'dock', view_type: ViewType.PROJECT, pointer: PROJECT });
    expect(shown).toEqual([{ link }]);
    expect(paths).toEqual([`/dock/project/${PROJECT}`]);
  });

  it('opens another session on its own page', async () => {
    const { paths } = await clickInVibe(OTHER, { kind: 'dock', view_type: ViewType.SHELL, pointer: OTHER });
    expect(paths).toHaveLength(1);
    expect(paths[0]).toContain(OTHER);
  });

  it('leaves a file to the Display', async () => {
    const { shown, paths } = await clickInVibe('notes.txt:3', { kind: 'vfs', path: '/w/p/notes.txt', line: 3 });
    expect(shown).toEqual([{ link: '/w/p/notes.txt:3' }]); // the path it found: one lookup, not two
    expect(paths).toEqual([]);
  });

  /** A file no project owns: a raw Assets address has no tab of its own (`assets|all`), so it opened a nameless one. */
  it.each([
    ['Vibe', `/dock/vibe/agentic_process-${PROC}`, `|@agentic_process-${PROC}`],
    ['plain', `/dock/shell/agentic_process-${PROC}?viewMode=standard`, ''],
  ])('a file opened as a tab from a %s session is addressed in its project', async (_, here, host) => {
    window.history.pushState({}, '', here);
    const process = new AgenticProcess({ id: PROC, visible: true, project_id: PROJECT } as never);
    vi.spyOn(AgenticProcess, 'getByIdFromCache').mockReturnValue(process);
    vi.spyOn(process, 'resolveDisplayTarget').mockResolvedValue({ kind: 'vfs', path: '/elsewhere/notes.md' });
    const navigate = vi.fn();
    await new NavigationActions(navigate).openLink('/elsewhere/notes.md', process, PROC);
    expect(navigate).toHaveBeenCalledTimes(1);
    const opened = DockPointer.fromUrl(String(navigate.mock.calls[0][0]));
    expect(opened.pointer).toMatch(new RegExp(`^${PROJECT}/editor/.*notes\\.md$`));
    expect(opened.tabHash).toMatch(new RegExp(`^project\\|.*notes\\.md${host.replace('|', '\\|')}$`));
  });

  it('a name several files have is a question on every way to open it: nothing shown, no error, no web page', async () => {
    const process = new AgenticProcess({ id: PROC, visible: true } as never);
    const show = vi.spyOn(process, 'show').mockResolvedValue();
    const files = ['a', 'b'].map((d) => ({ path: `/w/${d}/README.md`, folder: `w/${d}` }));
    vi.spyOn(process, 'resolveDisplayTarget').mockResolvedValue({ kind: 'files', files });
    const error = vi.spyOn(notify, 'error');
    const navigation = new NavigationActions(vi.fn());
    for (const open of [
      () => navigation.showLinkInDisplay('README.md', process),
      () => navigation.openLink('README.md', process),
      () => navigation.openLinkInBrowser('README.md', process),
      () => navigation.enterVibe({ link: 'README.md', source: process, host: process }),
    ])
      await expect(open()).rejects.toBeInstanceOf(SeveralFiles);
    expect(show).not.toHaveBeenCalled();
    expect(error).not.toHaveBeenCalled();
  });
});
