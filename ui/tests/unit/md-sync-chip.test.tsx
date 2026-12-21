/**
 * The footer's MD chip: there only when syncmd reports something to do in the project or a package it
 * uses; its popover lists each one's stale files and unsynced sources, and Sync / Add act on that one.
 */
import '@testing-library/jest-dom/vitest';
import { i18n } from '@lingui/core';
import { I18nProvider } from '@lingui/react';
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';

import {
  createSyncmdNotFoundWarning,
  mdSyncService,
  MdSyncState,
  MdSyncUnsyncedKind,
  refreshMdSync,
  type MdSyncProject,
  type MdSyncStatus,
} from '@sdk';
import { MdSyncChip } from '@src/components/footer/MdSyncChip';

i18n.loadAndActivate({ locale: 'en', messages: {} });

const status = (over: Partial<MdSyncStatus> = {}): MdSyncStatus => ({
  state: MdSyncState.OK,
  version: '0.2.0',
  stale: [],
  unsynced: [],
  install_hint: '',
  detail: '',
  ...over,
});
const drifted = status({
  stale: [{ name: 'instructions', kind: 'claude_md', source: 'CLAUDE.md', targets: ['AGENTS.md'] }],
  unsynced: [{ source: 'cursor', kind: MdSyncUnsyncedKind.UNSYNCED_COPY, paths: ['.cursorrules'] }],
});

const own = (answer: MdSyncStatus): MdSyncProject => ({ name: 'app', root: '/app', package: false, status: answer });
const used = (name: string, files: number): MdSyncProject => ({
  name,
  root: `/${name}`,
  package: true,
  status: status({
    stale: Array.from({ length: files }, (_, i) => ({
      name: `${name}-${i}`,
      kind: 'skill',
      source: `.claude/skills/${i}/SKILL.md`,
      targets: [`.agents/skills/${i}/SKILL.md`],
    })),
  }),
});
const group = (name: string) => within(screen.getByTestId(`md-sync-project-${name}`));

async function show(answer: MdSyncStatus, project: string, packages: MdSyncProject[] = []) {
  vi.spyOn(mdSyncService, 'status').mockResolvedValue([own(answer), ...packages]);
  await refreshMdSync(project);
  render(
    <I18nProvider i18n={i18n}>
      <MdSyncChip />
    </I18nProvider>,
  );
}

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it('is not there when everything is in sync, or syncmd is missing', async () => {
  await show(status(), 'in-sync');
  expect(screen.queryByTestId('footer-md-sync-chip')).toBeNull();
  cleanup();
  await show(status({ state: MdSyncState.UNAVAILABLE, install_hint: 'npm install -g syncmd' }), 'no-tool');
  expect(screen.queryByTestId('footer-md-sync-chip')).toBeNull();
});

it('lists what is out of sync, and Sync and Add act on it', async () => {
  await show(drifted, 'drifted');
  const sync = vi.spyOn(mdSyncService, 'sync').mockResolvedValue(status({ unsynced: drifted.unsynced, written: 1 }));
  const add = vi.spyOn(mdSyncService, 'addSource').mockResolvedValue(status());

  fireEvent.click(screen.getByTestId('footer-md-sync-chip'));
  expect(screen.getByTestId('md-sync-stale-instructions')).toHaveTextContent('AGENTS.md· behind CLAUDE.md');

  fireEvent.click(screen.getByTestId('md-sync-run'));
  expect(await screen.findByTestId('md-sync-done')).toHaveTextContent('1 file updated');
  expect(sync).toHaveBeenCalledWith('drifted', '/app');
  expect(screen.queryByTestId('md-sync-stale-instructions')).toBeNull();

  fireEvent.click(screen.getByTestId('md-sync-add-cursor'));
  await vi.waitFor(() => expect(screen.queryByTestId('md-sync-source-cursor')).toBeNull());
  expect(add).toHaveBeenCalledWith('drifted', '/app', 'cursor');
});

it('counts what it found, names the active sources, and an entry opens a card that syncs only it', async () => {
  const stale = { ...drifted.stale[0], preview: ['-# Old rules', '+# Rules v2'] };
  await show(status({ ...drifted, stale: [stale], active: ['claude', 'agents'] }), 'carded');
  const sync = vi.spyOn(mdSyncService, 'sync').mockResolvedValue(status({ unsynced: drifted.unsynced, written: 1 }));

  fireEvent.click(screen.getByTestId('footer-md-sync-chip'));
  expect(screen.getByTestId('md-sync-counts')).toHaveTextContent('2 sources found·1 to sync·1 not synced');
  expect(screen.getByTestId('md-sync-active')).toHaveTextContent('Syncingclaudeagents');

  fireEvent.click(within(screen.getByTestId('md-sync-stale-instructions')).getAllByRole('button')[0]);
  const card = within(screen.getByTestId('md-sync-card-instructions'));
  expect(card.getByTestId('md-sync-preview')).toHaveTextContent('- # Old rules+ # Rules v2');
  fireEvent.click(card.getByTestId('md-sync-run-one'));
  expect(await card.findByTestId('md-sync-done')).toHaveTextContent('1 file updated');
  expect(sync).toHaveBeenCalledWith('carded', '/app', 'instructions');

  fireEvent.click(screen.getByTestId('md-sync-back'));
  fireEvent.click(within(screen.getByTestId('md-sync-source-cursor')).getAllByRole('button')[0]);
  expect(screen.getByTestId('md-sync-card-cursor')).toHaveTextContent('.cursorrules');
});

it('Delete deletes a source\'s files, and a refusal leaves the list with what syncmd said', async () => {
  await show(drifted, 'deleting');
  const refusal = 'syncmd: 1 file(s) are untracked or have uncommitted changes';
  const del = vi
    .spyOn(mdSyncService, 'deleteSource')
    .mockResolvedValueOnce(status({ state: MdSyncState.ERROR, detail: refusal }))
    .mockResolvedValue(status({ stale: drifted.stale }));

  fireEvent.click(screen.getByTestId('footer-md-sync-chip'));
  fireEvent.click(screen.getByTestId('md-sync-delete-cursor'));
  expect(await screen.findByText(refusal)).toBeInTheDocument();
  expect(screen.getByTestId('md-sync-source-cursor')).toBeInTheDocument();

  fireEvent.click(screen.getByTestId('md-sync-delete-cursor'));
  await vi.waitFor(() => expect(screen.queryByTestId('md-sync-source-cursor')).toBeNull());
  expect(del).toHaveBeenLastCalledWith('deleting', '/app', 'cursor');
  expect(screen.getByTestId('md-sync-stale-instructions')).toBeInTheDocument();
});

it('lists the project first, then each package that has something to do, and syncs one at a time', async () => {
  await show(drifted, 'grouped', [used('lib', 5), used('fine', 0), used('deep', 2)]);
  const sync = vi.spyOn(mdSyncService, 'sync').mockResolvedValue(status({ written: 5 }));

  fireEvent.click(screen.getByTestId('footer-md-sync-chip'));
  expect(screen.getAllByTestId(/^md-sync-project-/).map((e) => e.dataset.testid)).toEqual([
    'md-sync-project-app',
    'md-sync-project-lib',
    'md-sync-project-deep',
  ]);
  expect(group('app').queryByText('· package')).toBeNull();
  expect(group('lib').getByText('· package')).toBeInTheDocument();

  // A package shows its first files, then the rest on request.
  expect(group('lib').getAllByTestId(/^md-sync-stale-/)).toHaveLength(3);
  fireEvent.click(group('lib').getByText('+ 2 more'));
  expect(group('lib').getAllByTestId(/^md-sync-stale-/)).toHaveLength(5);

  fireEvent.click(group('lib').getByTestId('md-sync-run'));
  expect(await group('lib').findByTestId('md-sync-done')).toHaveTextContent('5 files updated');
  expect(sync).toHaveBeenCalledExactlyOnceWith('grouped', '/lib');
  expect(group('app').getByTestId('md-sync-run')).toHaveTextContent('Sync 1 file');
  expect(group('deep').getByTestId('md-sync-run')).toHaveTextContent('Sync 2 files');
});

it('is there when only a package is behind', async () => {
  await show(status(), 'package-only', [used('lib', 1)]);
  fireEvent.click(screen.getByTestId('footer-md-sync-chip'));
  expect(screen.queryByTestId('md-sync-project-app')).toBeNull();
  expect(screen.getByTestId('md-sync-project-lib')).toBeInTheDocument();
});

it('a read that began before a sync does not bring the old list back', async () => {
  await show(drifted, 'raced');
  let answerOld: (projects: MdSyncProject[]) => void = () => undefined;
  const read = vi
    .spyOn(mdSyncService, 'status')
    .mockReturnValueOnce(new Promise((resolve) => (answerOld = resolve)))
    .mockResolvedValue([own(status())]);
  void refreshMdSync('raced');
  await vi.waitFor(() => expect(read).toHaveBeenCalledTimes(1));
  vi.spyOn(mdSyncService, 'sync').mockResolvedValue(status({ written: 1 }));
  fireEvent.click(screen.getByTestId('footer-md-sync-chip'));
  fireEvent.click(screen.getByTestId('md-sync-run'));
  await screen.findByTestId('md-sync-done');
  await act(() => Promise.resolve(answerOld([own(drifted)])));
  await vi.waitFor(() => expect(read).toHaveBeenCalledTimes(2));
  await vi.waitFor(() => expect(screen.queryByTestId('md-sync-stale-instructions')).toBeNull());
});

it('a missing syncmd is an informational warning that carries the command', () => {
  const warning = createSyncmdNotFoundWarning({ version: '', install_hint: 'npm install -g syncmd' });
  expect(warning.diagnosable).toBe(false);
  expect(warning.description).toContain('npm install -g syncmd');
});
