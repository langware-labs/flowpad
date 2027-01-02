/** A document may be on screen in another project than its own: the block browser shows the blocks of the project it names. */
import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import apiClient from '@sdk/client';

const at = vi.hoisted(() => ({ dock: null as unknown, openDock: vi.fn() }));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ currentDock: at.dock, navigation: { openDock: at.openDock } }),
}));
vi.mock('@src/hooks/useContext', () => ({ useContext: () => ({ project: { id: 'open' } }) }));

import { BlockBrowserView } from '@src/components/tags/BlockBrowserView';
import { DockPointer } from '@src/navigation/DockPointer';

const block = (tag: string, depends_on: string[] = []) => ({
  doc_id: 'doc',
  doc_title: 'Doc',
  block: { tag, depends_on, statements: [{ text: 'A rule.', basis: 'stated' }] },
});
const BLOCKS: Record<string, unknown[]> = {
  '/api/v1/tags/blocks?project=open': [block('tags.name')],
  '/api/v1/tags/blocks?project=other': [block('tags.name', ['a.doc']), block('tags.find', ['tags.name'])],
};

beforeEach(() => {
  Element.prototype.scrollIntoView = vi.fn(); // jsdom has none; the tag list brings the current tag into view
  vi.spyOn(apiClient, 'get').mockImplementation((path: string) => Promise.resolve({ blocks: BLOCKS[path] }));
});
afterEach(() => vi.restoreAllMocks());

const show = (dock: DockPointer) => {
  at.dock = dock;
  render(
    <QueryClientProvider client={new QueryClient()}>
      <BlockBrowserView />
    </QueryClientProvider>,
  );
};
const opened = () => at.openDock.mock.lastCall?.[0] as DockPointer;

describe('the project of the block browser', () => {
  it('is the one its address names, and stays so on every way out', async () => {
    show(DockPointer.forBlockBrowser('tags.name', { project: 'other' }));
    await userEvent.click(await screen.findByTitle('tags.find'));
    expect(opened().toUrl('/')).toBe('/dock/tag/blocks/tags.find?project=other');
    expect(opened().scopeProjectId).toBeNull(); // the window stays in its project

    await userEvent.click(screen.getByTitle('a.doc')); // a tag no block has
    expect(opened().toUrl('/')).toBe('/dock/tag/browse/a.doc?project=other');

    await userEvent.click(screen.getByTestId('tb-switch-tags'));
    expect(opened().options).toEqual({ project: 'other', type: 'statement_doc' });
  });

  it('is the open one without a name', async () => {
    show(DockPointer.forBlockBrowser('tags.name'));
    await screen.findByText('tags.name');
    expect(screen.queryByTitle('tags.find')).toBeNull();
  });
});
