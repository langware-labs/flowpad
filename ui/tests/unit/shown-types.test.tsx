/** A document with statements is shown as Statements wherever it appears, and the answer follows its text. */
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { act, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ConnectionManager, dataManager } from '@sdk';
import apiClient from '@sdk/client';
import { ShownTypesProvider, useShownType, viewsOf } from '@src/hooks/use-shown-types';

const ID = '3f2b8c1e-7a4d-4e9b-9c6a-1d2e3f4a5b6c';
const PATH = '/Users/me/kb/rules.md';
const ROW = { id: ID, type: 'markdown', path: PATH, shown_as: 'statement_doc' };

function Shown() {
  const shownType = useShownType();
  return (
    <p>
      {shownType('markdown', { id: ID })} {shownType('file', { path: PATH })} {shownType('markdown', { id: 'other' })}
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
    { type_name: 'markdown' },
    { type_name: 'statement_doc', view_of: { type: 'markdown', field: 'statement_doc.blocks' } },
  ] as never);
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
    await screen.findByText('statement_doc statement_doc markdown');

    change('update', doc([])); // its last block was removed
    await screen.findByText('markdown file markdown');
    change('update', doc([{ tag: 'a.b' }])); // and one written again
    await screen.findByText('statement_doc statement_doc markdown');
    change('delete');
    await screen.findByText('markdown file markdown');
    expect(get).toHaveBeenCalledTimes(1);
  });

  it('names the views of a type', () => {
    expect(viewsOf('markdown')).toEqual(['statement_doc']);
    expect(viewsOf('skill')).toEqual([]);
  });
});
