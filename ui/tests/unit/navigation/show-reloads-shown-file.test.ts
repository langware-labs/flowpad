/** Re-showing an open file bumps its revision, so its preview reloads — a rewrite on disk fires no FS event. */
import { renderHook } from '@testing-library/react';
import { AgenticProcess, dataManager, fsStore, TypeId } from '@sdk';
import { describe, expect, it, vi } from 'vitest';

vi.mock('@sdk/react/hooks', () => ({ useEntityOps: () => undefined }));
vi.mock('@src/navigation/present-dock-tab', () => ({ presentDockTab: vi.fn(async () => undefined) }));

import { useShowTargetListener } from '@src/hooks/use-show-target-listener';
import { LOCAL_COMPUTE_NODE } from '@src/navigation/asset-doc-types';

const PATH = '/tmp/report/index.html';
const PROCESS = new TypeId(AgenticProcess.type, '2089496f-5bd1-484c-83d8-6f43f6da0c50');

const revision = () => fsStore.getState().getRevision(LOCAL_COMPUTE_NODE, PATH);
const show = () =>
  dataManager.emit('on_entity_event', PROCESS, 'on_show', {
    kind: 'vfs',
    path: PATH,
    placement: { tab_id: 'tab-1', host: false, project_id: null },
  });

describe('a live show of a file', () => {
  it('bumps the file revision on every show, so an open preview reloads', () => {
    renderHook(() => useShowTargetListener());
    const before = revision();
    show();
    show();
    expect(revision()).toBe(before + 2);
  });
});
