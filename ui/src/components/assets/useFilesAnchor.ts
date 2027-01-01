import { useMemo } from 'react';
import { normalizeRel } from '@src/components/browseable-tree/adapters/fsFolderRoot';

/** Where the project tree's "Files" root points: the project's folder, or its name while it has none. */
export function useFilesAnchor(project: { fs_storage_mount_path?: string | null; name?: string | null } | null | undefined): string {
  // Keyed on the VALUES: the SDK updates a cached entity in place, so the object stays the same
  // one when set-up fills in its folder.
  const mount = project?.fs_storage_mount_path;
  const name = project?.name;
  return useMemo(() => (project ? normalizeRel(mount || name || '') : ''), [project, mount, name]);
}
