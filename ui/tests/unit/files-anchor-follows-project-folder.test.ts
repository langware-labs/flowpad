/**
 * The project tree's "Files" root follows the project's folder.
 *
 * Setting up a shared project fills `fs_storage_mount_path` on the SAME cached Project object
 * (the SDK updates entities in place). The Files root must move to that folder on the next
 * render — it used to stay on the project's name, so the panel listed an empty folder until a
 * full reload.
 */
import { renderHook } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { useFilesAnchor } from '@src/components/assets/useFilesAnchor';

describe('useFilesAnchor', () => {
  it('moves to the folder when set-up fills it in on the same project object', () => {
    const project: { name: string; fs_storage_mount_path?: string } = { name: 'ai-course' };
    const { result, rerender } = renderHook(() => useFilesAnchor(project));
    expect(result.current).toBe('ai-course');

    project.fs_storage_mount_path = '/root/Flowpad workspace/ai-course';
    rerender();

    expect(result.current).toBe('root/Flowpad workspace/ai-course');
  });
});
