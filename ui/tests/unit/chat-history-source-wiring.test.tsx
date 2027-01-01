/**
 * FLOWPAD-2030 — what `useChatHistory` still owns now the filter moved into
 * `useWorkerHistory`: passing `fetchedCount` through untouched (paging compares
 * it against the page limit) and grouping the rows it is handed.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { renderHook } from '@testing-library/react';
import { useWorkerHistory, type WorkerHistoryEntry } from '@src/hooks/useWorkerHistory';
import { ALL_SCOPE_FILTER } from '@sdk/utils/scope-filter';

vi.mock('@src/hooks/useWorkerHistory', async (orig) => ({
  ...(await orig<typeof import('@src/hooks/useWorkerHistory')>()),
  useWorkerHistory: vi.fn(),
}));

const live = vi.hoisted(() => ({ data: [] as unknown[] | undefined }));
vi.mock('@sdk/react/hooks', () => ({
  useEntitiesQuery: () => ({ data: live.data }),
}));

import { useChatHistory } from '@src/components/chats-navigator/useChatHistory';

const mockUseWorkerHistory = vi.mocked(useWorkerHistory);

function entry(overrides: Partial<WorkerHistoryEntry>): WorkerHistoryEntry {
  return {
    worker_type: 'claude',
    worker_id: 'w',
    project_id: null,
    project_name: null,
    project_cwd: null,
    last_active_time: new Date().toISOString(),
    name: 'A chat',
    last_prompt: null,
    git_branch: null,
    message_count: 3,
    agentic_process_id: null,
    ...overrides,
  };
}

function render(entries: WorkerHistoryEntry[], fetchedCount: number) {
  mockUseWorkerHistory.mockReturnValue({ entries, fetchedCount, isLoading: false, refetch: vi.fn() });
  const { result } = renderHook(() => useChatHistory({ scope: ALL_SCOPE_FILTER, search: '' }, 50, 1));
  return result.current;
}

describe('useChatHistory — wiring to its source hook', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    live.data = [];
  });

  it('passes fetchedCount through untouched, even when scope hides rows', () => {
    // `total` is what is displayed; `fetchedCount` is what the backend returned.
    const { total, fetchedCount } = render([entry({ worker_id: 'a' }), entry({ worker_id: 'b' })], 7);

    expect(total).toBe(2);
    expect(fetchedCount).toBe(7);
  });

  it('still groups the rows it is given into recency buckets', () => {
    const { buckets } = render([entry({ worker_id: 'a' })], 1);

    expect(buckets).toHaveLength(1);
    expect(buckets[0].entries.map((e) => e.worker_id)).toEqual(['a']);
  });

  it('keeps the opened chat on top while a new session joins the list', () => {
    const at = (worker_id: string, hours: number) =>
      entry({ worker_id, last_active_time: new Date(Date.now() - hours * 3600_000).toISOString() });
    const show = (...entries: WorkerHistoryEntry[]) =>
      mockUseWorkerHistory.mockReturnValue({ entries, fetchedCount: entries.length, isLoading: false, refetch: vi.fn() });

    show(at('a', 1), at('b', 2));
    live.data = [{ id: '7f3f0a52-0b5e-4c1c-9a53-1f4d1c2b3a01', session_id: 'b', last_active_at: Date.now() }];
    const { result, rerender } = renderHook(() => useChatHistory({ scope: ALL_SCOPE_FILTER, search: '' }, 50, 1));
    const order = () => result.current.buckets.flatMap((b) => b.entries.map((e) => e.worker_id));
    expect(order()).toEqual(['b', 'a']);

    show(at('new', 3), at('a', 1), at('b', 2));
    live.data = undefined; // the changed query has not loaded yet
    rerender();
    expect(order()).toEqual(['b', 'a', 'new']);
  });
});
