/** A document with statements is shown as Statements wherever it appears, and the answer follows its text. */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ConnectionManager, dataManager } from '@sdk';
import apiClient from '@sdk/client';
import { ShownTypesProvider, useOwnIcon, useShownType, viewsOf } from '@src/hooks/use-shown-types';

const ID = '3f2b8c1e-7a4d-4e9b-9c6a-1d2e3f4a5b6c';
const PATH = '/Users/me/kb/rules.md';
const ROW = { id: ID, type: 'markdown', path: PATH, shown_as: 'statement_doc' };

function Shown() {
  const shownType = useShownType();
  const own = useOwnIcon();
  return (
    <p>
      {shownType('markdown', { id: ID })} {shownType('file', { path: PATH })} {shownType('markdown', { id: 'other' })}{' '}
      {own({ id: ID })?.icon ?? 'none'} {own({ path: PATH })?.icon_pack || 'none'}{' '}
      {own({ id: ID })?.color || 'none'}
    </p>
  );
}

const change = (op: string, data?: object) =>
  act(() => {
    (ConnectionManager.getInstance() as unknown as { emit: (...a: unknown[]) => void }).emit(
      'on_data_op',
      `markdown-${ID}`,
      op,
      data,
    );
  });
const doc = (blocks: object[]) => ({ asset_ref: PATH, statement_doc: { heading: 'Rules', blocks } });

beforeEach(() => {
  vi.spyOn(dataManager, 'getAllTypeInfos').mockReturnValue([
    { type_name: 'markdown', icon_field: 'icon', icon_color_field: 'icon_color' },
    { type_name: 'statement_doc', view_of: { type: 'markdown', field: 'statement_doc.blocks' } },
  ] as never);
  vi.spyOn(dataManager, 'getTypeInfo').mockReturnValue({ type_name: 'markdown', icon_field: 'icon', icon_color_field: 'icon_color' } as never);
});
afterEach(() => vi.restoreAllMocks());

describe('the shown type', () => {
  it('is read by id or by path, and follows a change without asking again', async () => {
    const get = vi.spyOn(apiClient, 'get').mockResolvedValue({ shown: [ROW] });
    render(
      <QueryClientProvider client={new QueryClient()}>
        <ShownTypesProvider>
          <Shown />
        </ShownTypesProvider>
      </QueryClientProvider>,
    );
    await screen.findByText('statement_doc statement_doc markdown none none none');

    change('update', doc([])); // its last block was removed
    await screen.findByText('markdown file markdown none none none');
    change('update', doc([{ tag: 'a.b' }])); // and one written again
    await screen.findByText('statement_doc statement_doc markdown none none none');
    change('update', { ...doc([]), icon: 'kb.leaf', icon_pack: 'icon_pack-1', icon_color: 'pink' }); // it got an icon of its own
    await screen.findByText('markdown file markdown kb.leaf icon_pack-1 pink');
    change('update', { ...doc([]), icon: '' }); // and shows its type's again
    await screen.findByText('markdown file markdown none none none');
    change('delete');
    await screen.findByText('markdown file markdown none none none');
    expect(get).toHaveBeenCalledTimes(1);
  });

  it('names the views of a type', () => {
    expect(viewsOf('markdown')).toEqual(['statement_doc']);
    expect(viewsOf('skill')).toEqual([]);
  });
});
