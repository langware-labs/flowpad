/**
 * A cloud box never asks the hub for a machine's status: the box key the hub gave it is barred from
 * every `ops` command, so the read came back 403 and the user saw "Cloud Request Failed … Report it"
 * seconds after signing up (2026-12-10). A desktop holds the user's own key and still asks.
 */
import { cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({ kind: 'desktop', ops: [] as string[], nodes: [] as unknown[] }));

vi.mock('@sdk', async (importOriginal) => {
  const actual = await importOriginal<typeof import('@sdk')>();
  return {
    ...actual,
    dataContext: {
      workspaceTypeId: null,
      get caps() {
        return actual.runtimeCaps(h.kind as never);
      },
    },
  };
});

vi.mock('@sdk/react/hooks', () => ({
  useAuth: () => ({ user: { id: 'u1' } }),
  useEntitiesQuery: () => ({ data: h.nodes, isLoading: false, refetch: vi.fn() }),
}));

import { ComputeNode, RuntimeKind } from '@sdk';
import { resetSandboxStatusCache, useSandboxes } from '@src/hooks/use-sandboxes';

vi.spyOn(ComputeNode.prototype as never, 'ops' as never).mockImplementation(((op: string) => {
  h.ops.push(op);
  return Promise.resolve({ status: 'ready' });
}) as never);

afterEach(() => {
  cleanup();
  resetSandboxStatusCache();
  h.ops.length = 0;
});

describe('machine status read', () => {
  it.each([
    [RuntimeKind.DESKTOP, ['status']],
    [RuntimeKind.SANDBOX, []],
    [RuntimeKind.AGENT, []],
  ])('on %s asks %j', async (kind, asked) => {
    h.kind = kind;
    h.nodes = [new ComputeNode({ id: 'node-1', name: 'box', node_provider_id: 'sbx-1' } as never)];
    const { result } = renderHook(() => useSandboxes());
    await waitFor(() => expect(result.current.sandboxes).toHaveLength(1));
    await new Promise((r) => setTimeout(r, 0));
    expect(h.ops).toEqual(asked);
  });
});
