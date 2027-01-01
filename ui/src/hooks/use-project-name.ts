import { useMemo } from 'react';
import { TypeId } from '@sdk';
import type { Project } from '@sdk';
import { useEntity } from '@sdk/react/hooks';

/** The Project by id (cached); null until it resolves. */
export function useProject(projectId: string | null | undefined): Project | null {
  const typeId = useMemo(() => (projectId ? new TypeId('project', projectId) : null), [projectId]);
  return useEntity<Project>(typeId).data ?? null;
}

/** A project's display name by id; null until it resolves. */
export function useProjectName(projectId: string | null | undefined): string | null {
  return useProject(projectId)?.displayName ?? null;
}
