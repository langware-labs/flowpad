/**
 * Regression tests for entity hydration notification batching and concurrent-safe
 * `useEntity` snapshots (bucket #28).
 *
 * Prior to this fix:
 *  - `castAndDeepAssign` wrote every wire field through the entity Proxy `set` trap,
 *    firing `notifyPropertyChanged` per field even when values were unchanged (and
 *    deleting/re-assigning `shared_context_entities` on every hydration).
 *  - `onDataOp` (`update`) emitted a second `_notifyAllAliases` on top of hydration.
 *  - Constructing a new entity inside `castAndDeepAssign` fired per-field notifications
 *    for subclass field initializers (`new Shell(...)`).
 *  - `useEntity` mutated its shared `stateRef`/`snapshotRef` during render.
 */
import { act, cleanup, render, waitFor } from '@testing-library/react';
import React, { startTransition, useState } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AgenticProcess, dataManager, Project, Shell, TypeId } from '@sdk';
import { useEntity } from '@sdk/react/hooks';

afterEach(async () => {
  cleanup();
  vi.restoreAllMocks();
  await dataManager.clearCache();
});

describe('DataManager hydration notification batching', () => {
  it('suppresses notifications on no-op hydration (including context entity arrays) and coalesces multi-field updates to one', () => {
    const projectId = crypto.randomUUID();
    const procId = crypto.randomUUID();
    const typeId = new TypeId(AgenticProcess.type, procId);
    const createdAt = '2026-12-14T10:00:00.000Z';

    const wire = () => ({
      type: AgenticProcess.type,
      id: procId,
      name: 'initial name',
      project_id: projectId,
      status: 'idle',
      created_date: createdAt,
      shared_context_entities: [`${Project.type}-${projectId}`],
      private_context_entities: [],
      context_data: { mode: 'standard', nested: { count: 1 } },
    });

    // Seed cache via updateEntityFromJson.
    dataManager.updateEntityFromJson<AgenticProcess>(wire());
    const cached = dataManager.getByTypeIdFromCache<AgenticProcess>(typeId);
    expect(cached).toBeTruthy();
    expect(cached!.dirty).toBe(false);

    const listener = vi.fn();
    const unsub = dataManager.subscribe<AgenticProcess>(typeId, listener);
    const propSpy = vi.spyOn(dataManager, 'notifyPropertyChanged');

    try {
      // 1. Identical wire payload via castAndDeepAssign -> 0 notifications.
      dataManager.castAndDeepAssign(wire());
      expect(listener).toHaveBeenCalledTimes(0);
      expect(propSpy).toHaveBeenCalledTimes(0);
      expect(cached!.dirty).toBe(false);

      // 2. Identical wire payload via onDataOp('update') -> still 0 notifications.
      dataManager.onDataOp(typeId.toString(), 'update', wire());
      expect(listener).toHaveBeenCalledTimes(0);
      expect(propSpy).toHaveBeenCalledTimes(0);

      // 3. Multi-field update via onDataOp('update') -> exactly ONE coalesced notification.
      dataManager.onDataOp(typeId.toString(), 'update', {
        ...wire(),
        name: 'renamed',
        status: 'running',
      });
      expect(listener).toHaveBeenCalledTimes(1);
      expect(propSpy).toHaveBeenCalledTimes(0);
      expect(cached!.name).toBe('renamed');
      expect(cached!.status).toBe('running');
      expect(cached!.dirty).toBe(false);

      // 4. Nested plain-object mutation in context_data -> exactly ONE notification.
      listener.mockClear();
      dataManager.onDataOp(typeId.toString(), 'update', {
        ...wire(),
        name: 'renamed',
        status: 'running',
        context_data: { mode: 'standard', nested: { count: 2 } },
      });
      expect(listener).toHaveBeenCalledTimes(1);
      expect((cached!.context_data as { nested: { count: number } }).nested.count).toBe(2);

      // 5. Context entity wire array change -> exactly ONE notification and parsed TypeId[].
      listener.mockClear();
      const otherProjectId = crypto.randomUUID();
      dataManager.onDataOp(typeId.toString(), 'update', {
        ...wire(),
        name: 'renamed',
        status: 'running',
        context_data: { mode: 'standard', nested: { count: 2 } },
        shared_context_entities: [`${Project.type}-${projectId}`, `${Project.type}-${otherProjectId}`],
      });
      expect(listener).toHaveBeenCalledTimes(1);
      expect(cached!.sharedContextEntities.map((t) => t.id)).toEqual([projectId, otherProjectId]);
    } finally {
      unsub();
    }
  });

  it('does not emit per-field notifyPropertyChanged during castAndDeepAssign entity construction', () => {
    const shellId = crypto.randomUUID();
    const propSpy = vi.spyOn(dataManager, 'notifyPropertyChanged');

    const shell = dataManager.castAndDeepAssign<Shell>({
      type: Shell.type,
      id: shellId,
      name: 'fresh shell',
      workdir: '/tmp',
      status: 'running',
    });

    expect(shell).toBeInstanceOf(Shell);
    expect(shell.dirty).toBe(false);
    expect(propSpy).toHaveBeenCalledTimes(0);
  });
});

describe('useEntity concurrent transition safety', () => {
  it('switches TypeId cleanly inside React.startTransition without tearing or leaking stale entity data', async () => {
    const idA = crypto.randomUUID();
    const idB = crypto.randomUUID();
    const typeIdA = new TypeId(Project.type, idA);
    const typeIdB = new TypeId(Project.type, idB);

    dataManager.updateEntityFromJson<Project>({ type: Project.type, id: idA, name: 'Project A' });
    dataManager.updateEntityFromJson<Project>({ type: Project.type, id: idB, name: 'Project B' });

    let triggerSwitch!: (next: TypeId | null) => void;
    const seen: Array<string | null | undefined> = [];

    function Harness() {
      const [target, setTarget] = useState<TypeId | null>(typeIdA);
      triggerSwitch = (next) => startTransition(() => setTarget(next));
      const { data } = useEntity<Project>(target);
      seen.push(data === undefined ? undefined : (data?.name ?? null));
      return <div data-testid="name">{data?.name ?? 'none'}</div>;
    }

    const { getByTestId } = render(<Harness />);
    expect(getByTestId('name').textContent).toBe('Project A');

    act(() => {
      triggerSwitch(typeIdB);
    });
    await waitFor(() => expect(getByTestId('name').textContent).toBe('Project B'));

    act(() => {
      triggerSwitch(null);
    });
    await waitFor(() => expect(getByTestId('name').textContent).toBe('none'));

    // Switching back to cached A must immediately read A without flashing B.
    seen.length = 0;
    act(() => {
      triggerSwitch(typeIdA);
    });
    await waitFor(() => expect(getByTestId('name').textContent).toBe('Project A'));
    expect(seen).not.toContain('Project B');
  });
});
