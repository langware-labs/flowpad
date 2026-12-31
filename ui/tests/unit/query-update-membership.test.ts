/**
 * Regression test for the match-filtered live-query membership gap.
 *
 * Bug ("tab won't close"): closing a content tab flips its `Tab.visible` to
 * false (a soft close — the row persists, ride the non-null wire rule). That
 * arrives at the SDK as a DataOp **update**, not a delete. `onDataOp` only
 * maintained watched-query membership on `create`/`delete`; an `update` that
 * pushed an entity OUT of a `match` filter left it lingering in the cached
 * query results until some unrelated refetch happened to re-run the query —
 * so the `visible:true` strip query kept the closed tab and the chip stayed
 * on screen (intermittently, depending on whether a refetch fired).
 *
 * Fix: ts_sdk/src/FlowSync/store.ts `onDataOp` — on `update`, reconcile each
 * watched query of that type: drop rows that no longer match (local splice, no
 * network); refetch only when a row newly matches (so the server applies scope).
 *
 * Narrowest reproducing layer: drive `dataManager.onDataOp` directly against a
 * real watched query — no browser, no mocks beyond the initial HTTP fetch.
 */

import { dataManager, QueryFilter, QueryRequest, Tab, TypeId } from '@sdk';
import apiClient from '@sdk/client';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const ID = '60c389a8-5ea3-4e41-950e-4d7049099826';
const OTHER_ID = '7b1f4d2c-1c2e-4a9b-8f3d-0a1b2c3d4e5f';
const POINTER = 'lens|claude/transcript/2e10503b-491f-4989-bcf7-eb7840083e62';

function tabJson(visible: boolean, extra: object = {}) {
  return { type: 'tab', id: ID, pointer: POINTER, visible, ...extra };
}

function fireUpdate(data: object) {
  (dataManager as any).onDataOp(new TypeId('tab', ID).toString(), 'update', data);
}

function watchedFor(request: QueryRequest) {
  return (dataManager as any).watchedQueries.getWatchedQuery(request);
}

describe('DataManager: UPDATE reconciles match-filtered live-query membership', () => {
  beforeEach(async () => {
    await dataManager.clearCache();
    vi.restoreAllMocks();
  });

  afterEach(() => vi.restoreAllMocks());

  it('drops a soft-closed Tab (visible→false) from a visible:true watch, reactively, no refetch', async () => {
    vi.spyOn(apiClient, 'get').mockResolvedValue([tabJson(true)] as any);
    const seen: number[] = [];
    const request = new QueryRequest({
      type: Tab.type,
      scope: [],
      name: 'test:visibleTabs',
      query: new QueryFilter({ match: { visible: true } }),
      callback: (rows: unknown[]) => seen.push(rows.length),
    });

    const unsub = await dataManager.watchQuery(request);
    const wq = watchedFor(request);
    expect(wq.results.length).toBe(1); // initial fetch delivered the visible tab

    // Restore the spy so the FIX's "drop locally" path is asserted with NO network.
    vi.restoreAllMocks();
    const getSpy = vi.spyOn(apiClient, 'get');

    // Close: the update flips visible→false (the membership-removal wire signal).
    fireUpdate(tabJson(false));

    // BUG (unfixed): the closed tab lingers in results -> chip stays on screen.
    // FIX: removed locally and the callback re-fired with the shorter list.
    expect(wq.results.length).toBe(0);
    expect(seen[seen.length - 1]).toBe(0);
    expect(getSpy).not.toHaveBeenCalled(); // removal is a local splice, never a refetch

    unsub();
  });

  it('keeps a Tab that still matches after an unrelated field update (e.g. rename)', async () => {
    vi.spyOn(apiClient, 'get').mockResolvedValue([tabJson(true)] as any);
    const request = new QueryRequest({
      type: Tab.type,
      scope: [],
      name: 'test:visibleTabs:rename',
      // Distinct match (adds `pointer`) so this is a separate watched query from
      // the first test — the watch key is type+query+scope, not the name.
      query: new QueryFilter({ match: { visible: true, pointer: POINTER } }),
      callback: () => {},
    });

    const unsub = await dataManager.watchQuery(request);
    const wq = watchedFor(request);
    expect(wq.results.length).toBe(1);

    fireUpdate(tabJson(true, { name: 'Renamed' }));

    expect(wq.results.length).toBe(1); // still matches visible:true — stays
    unsub();
  });

  it('re-sorts an ordered page when the field it is ordered by changes', async () => {
    const OTHER = '7b1f4d2c-1c2e-4a9b-8f3d-0a1b2c3d4e5f';
    vi.spyOn(apiClient, 'get').mockResolvedValue(
      Object.assign(
        [
          { type: 'tab', id: OTHER, pointer: POINTER, visible: true, lane: 'sorted', updated_date: '2026-10-20T00:00:00Z' },
          tabJson(true, { lane: 'sorted', updated_date: '2026-10-10T00:00:00Z' }),
        ],
        { has_more: false, next_offset: 2 },
      ) as any,
    );
    const request = new QueryRequest({
      type: Tab.type,
      scope: [],
      query: new QueryFilter({ match: { visible: true, lane: 'sorted' }, limit: 10, order_by: { updated_date: 'desc' } }),
      callback: () => {},
    });
    const unsub = await dataManager.watchQuery(request);
    const wq = watchedFor(request);
    expect(wq.results.map((e: any) => e.id)).toEqual([OTHER, ID]);

    fireUpdate(tabJson(true, { lane: 'sorted', updated_date: '2026-10-22T00:00:00Z' }));

    expect(wq.results.map((e: any) => e.id)).toEqual([ID, OTHER]);
    unsub();
  });
  it('answers a shared context edge on the row, and asks the server for any other edge', async () => {
    const CONV = 'conversation-7b0a54d1-1d0e-4c7e-9a52-0d9a6f3b2c11';
    const linked = (extra: object = {}) => tabJson(true, { shared_context_entities: [CONV], ...extra });
    const watch = async (direction: 'out' | 'in') => {
      const request = new QueryRequest({
        type: Tab.type,
        scope: [],
        name: `test:edgeTabs:${direction}`,
        query: new QueryFilter({ match: QueryFilter.edge('context', 'shared', direction, CONV) }),
        callback: () => {},
      });
      const unsub = await dataManager.watchQuery(request);
      return { request, wq: watchedFor(request), unsub };
    };
    const get = vi.spyOn(apiClient, 'get').mockResolvedValue([linked()] as any);

    // On the row: a rename stays local, and losing the link drops the row — no request either way.
    const out = await watch('out');
    expect(out.request.query!.asksServer).toBe(false);
    expect(out.request.query!.forServer(() => false)!.toJSON().filter.match).toEqual({
      op: '$EDGE',
      operands: ['context', 'shared', 'out', CONV],
    });
    const asked = get.mock.calls.length;
    fireUpdate(linked({ title: 'renamed' }));
    expect(out.wq.results).toHaveLength(1);
    fireUpdate(tabJson(true, { shared_context_entities: [] }));
    expect(out.wq.results).toHaveLength(0);
    expect(get.mock.calls.length).toBe(asked);
    out.unsub();

    // Not on the row (an edge coming in): only the server knows, so the list is asked again.
    get.mockResolvedValue([linked()] as any);
    const into = await watch('in');
    expect(into.request.query!.asksServer).toBe(true);
    const before = get.mock.calls.length;
    get.mockResolvedValue([] as any);
    fireUpdate(linked({ title: 'renamed again' }));
    await vi.waitFor(() => expect(into.wq.results).toHaveLength(0));
    expect(get.mock.calls.length).toBe(before + 1);
    into.unsub();
  });

  it('keeps what changes while the list is being asked for again', async () => {
    const tab = (id: string, visible: boolean) => ({ type: 'tab', id, pointer: POINTER, visible, lane: 'meanwhile' });
    const change = (id: string, visible: boolean) =>
      (dataManager as any).onDataOp(new TypeId('tab', id).toString(), 'update', tab(id, visible));
    const get = vi.spyOn(apiClient, 'get').mockResolvedValue([] as any);
    const request = new QueryRequest({
      type: Tab.type,
      query: new QueryFilter({ match: { visible: true, lane: 'meanwhile' } }),
      callback: () => {},
    });
    const unsub = await dataManager.watchQuery(request);

    // ID joins, so the list is asked for again; the answer is older than the two changes that overtake it.
    let arrive = (_rows: unknown) => {};
    get.mockReturnValueOnce(new Promise((done) => (arrive = done)) as any);
    change(ID, true);
    get.mockResolvedValue([tab(OTHER_ID, true)] as any);
    change(OTHER_ID, true);
    change(ID, false);
    arrive([tab(ID, true)]);

    await vi.waitFor(() => expect(watchedFor(request).results?.map((row: any) => row.id)).toEqual([OTHER_ID]));
    unsub();
  });

  it('knows a row that changed meanwhile by its id, also when the list has it under its uname', async () => {
    const [gone, made] = [ID, OTHER_ID].map((id, i) => ({ type: 'wiki', id, uname: `notes-${i}` }));
    let arrive = (_rows: unknown) => {};
    vi.spyOn(apiClient, 'get').mockReturnValueOnce(new Promise((done) => (arrive = done)) as any);
    const request = new QueryRequest({ type: 'wiki', callback: () => {} });
    const watching = dataManager.watchQuery(request);

    (dataManager as any).onDataOp(`wiki-${gone.id}`, 'delete', gone);
    (dataManager as any).onDataOp(`wiki-${made.id}`, 'create', made);
    arrive([gone, made]);
    const unsub = await watching;

    expect(watchedFor(request).results.map((row: any) => row.id)).toEqual([made.id]);
    unsub();
  });

  // flowpad:capsule tag
  // version: 1
  // data:
  //   tags:
  //     breadcrumb.test.live_list_overtaken_answer.rules: FAILING? read this tag's rules before editing -
  //       a change that overtakes the answer of a paged or scoped list must make the list ask again
  // flowpad:endcapsule tag
  it.each([
    { list: 'paged', op: 'update', query: new QueryFilter({ match: { lane: 'overtaken' }, limit: 100 }), scope: [] },
    {
      list: 'scoped',
      op: 'create',
      query: new QueryFilter({ match: { lane: 'overtaken' } }),
      scope: [new TypeId('project', OTHER_ID)],
    },
    {
      list: 'incoming-edge',
      op: 'create',
      query: new QueryFilter({
        match: {
          op: '$AND',
          operands: [
            QueryFilter.edge('context', 'shared', 'in', `conversation-${OTHER_ID}`),
            { op: '$EQ', operands: ['lane', 'overtaken'] },
          ],
        },
      }),
      scope: [],
    },
  ])('asks again for a $list list when a row joined it before its answer was in', async ({ op, query, scope }) => {
    const change = (id: string, lane: string) =>
      (dataManager as any).onDataOp(new TypeId('tab', id).toString(), op, { ...tabJson(true), id, lane });
    let arrive = (_rows: unknown) => {};
    const answerLater = () => new Promise((done) => (arrive = done)) as any;
    const get = vi.spyOn(apiClient, 'get').mockReturnValueOnce(answerLater());
    const request = new QueryRequest({ type: Tab.type, query, scope, callback: () => {} });

    // The answer was made before the row was: the list is asked for once more, and has it.
    const watching = dataManager.watchQuery(request);
    change(ID, 'overtaken');
    get.mockResolvedValue([tabJson(true, { lane: 'overtaken' })] as any);
    arrive([]);
    const unsub = await watching;
    await vi.waitFor(() => expect(watchedFor(request).results?.map((row: any) => row.id)).toEqual([ID]));
    expect(get).toHaveBeenCalledTimes(2);

    // A change to a row that is not the list's asks nothing.
    get.mockReturnValueOnce(answerLater());
    const again = dataManager.query(request, true);
    change(OTHER_ID, 'elsewhere');
    arrive([tabJson(true, { lane: 'overtaken' })]);
    await again;
    await new Promise((done) => setTimeout(done, 5));
    expect(get).toHaveBeenCalledTimes(3);
    unsub();
  });
});
