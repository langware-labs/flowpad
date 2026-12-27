/**
 * A link clicked in a Vibe chat goes through the `flow show` channel. The Display takes what it
 * can hold; a project or another session never goes inside a workspace, so the click opens it.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AgenticProcess, type ShowTarget } from '@sdk';
import { NavigationActions } from '@src/navigation/NavigationActions';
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
    const { shown, paths } = await clickInVibe('notes.txt', { kind: 'vfs', path: '/w/p/notes.txt' });
    expect(shown).toEqual([{ link: 'notes.txt' }]);
    expect(paths).toEqual([]);
  });
});
