/** A Tags tab a click opened closes when Back goes past that click; one that was already open stays. */
import { beforeEach, expect, it, vi } from 'vitest';
import { tabManager } from '@sdk';
import { bindHistoryPosition, resetHistoryPositionForTests } from '@src/navigation/history-position-store';
import { closeFromUI } from '@src/tabs/close-running-tabs';
import { bindTagVisit, endTagVisit } from '@src/tabs/tag-visit';

vi.mock('@src/tabs/close-running-tabs', () => ({ closeFromUI: vi.fn() }));

const DOC = '/dock/automations';
const TAGS = '/dock/tag/browse/repro.one';
const tagsTab = { id: 'tags-tab' };
let open: boolean;
let subscribers: ((state: never) => void)[];
const router = { subscribe: (fn: (state: never) => void) => (subscribers.push(fn), () => undefined) };
const emit = (state: object) => subscribers.forEach((fn) => fn(state as never));
const at = (pathname: string) => ({ pathname, search: '' });

/** One navigation as the router reports it: on its way, then settled at `idx`. */
function go(action: 'PUSH' | 'POP', path: string, idx: number) {
  emit({ historyAction: action, location: at(DOC), navigation: { state: 'loading', location: at(path) } });
  if (path === TAGS) open = true;
  window.history.replaceState({ idx }, '');
  emit({ historyAction: action, location: at(path), navigation: { state: 'idle' } });
}

beforeEach(() => {
  open = false;
  vi.mocked(closeFromUI).mockReset();
  vi.spyOn(tabManager, 'findByDockKey').mockImplementation(() => (open ? tagsTab : null) as never);
  resetHistoryPositionForTests();
  endTagVisit();
  subscribers = [];
  bindHistoryPosition(router);
  bindTagVisit(router);
  go('PUSH', DOC, 5);
});

it('closes the tab when Back returns to where the tag was clicked', () => {
  go('PUSH', TAGS, 6);
  go('PUSH', TAGS, 7);
  go('POP', TAGS, 6);
  expect(closeFromUI).not.toHaveBeenCalled();
  go('POP', DOC, 5);
  expect(closeFromUI).toHaveBeenCalledWith([tagsTab]);
});

it('keeps a tab that was already open', () => {
  open = true;
  go('PUSH', TAGS, 6);
  go('POP', DOC, 5);
  expect(closeFromUI).not.toHaveBeenCalled();
});

it('keeps the tab while Back only returns from a later tab', () => {
  go('PUSH', TAGS, 6);
  go('PUSH', DOC, 7);
  go('PUSH', TAGS, 8);
  go('POP', DOC, 7);
  expect(closeFromUI).not.toHaveBeenCalled();
});

it('does not close the tab under the user when Back itself opens it', () => {
  go('POP', TAGS, 4);
  expect(closeFromUI).not.toHaveBeenCalled();
  go('POP', DOC, 3);
  expect(closeFromUI).toHaveBeenCalledTimes(1);
});
