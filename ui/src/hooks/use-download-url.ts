import { useMemo } from 'react';

import { TypeId, VFSPath } from '@sdk';
import { useFS } from '@src/hooks/useFS';
import { useProject } from '@src/hooks/useProject';

/**
 * Resolve a raw asset path to its backend fs `download` action URL. Accepts both
 * path forms the asset-editor grammar produces: a compute-node vpath
 * (`compute_node-@local/<rel>`) and a plain machine path; falls back to the
 * current project's compute node when the path carries no typeid. Shared by the
 * inline byte viewers (MediaViewer, PdfViewer). Returns `url: null` when no fs is
 * resolvable, so callers can render a "cannot resolve source" fallback.
 */
export function useDownloadUrl(path: string): {
  url: string | null;
  subPath: string;
  revision: number;
  typeId: TypeId | undefined;
} {
  const { project } = useProject();
  const parsed = useMemo(() => VFSPath.parse(path), [path]);
  const fallback = project?.typeId;
  const key = String(parsed.typeId ?? fallback ?? '');
  // One TypeId per id, not per render: callers key effects and memos on it.
  // eslint-disable-next-line react-hooks/exhaustive-deps
  const typeId = useMemo(() => parsed.typeId ?? fallback, [key]);
  const subPath = parsed.typeId ? parsed.machinePath : path;
  const fs = useFS(typeId);
  return {
    url: fs ? fs.getDownloadUrl(subPath) : null,
    subPath,
    revision: fs?.revision(subPath) ?? 0,
    typeId,
  };
}
