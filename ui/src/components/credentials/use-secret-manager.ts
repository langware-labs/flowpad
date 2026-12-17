import { useCallback } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { credentialsService, type CloudAccessState, type CloudDriver, type SecretVaultList, type VaultAccessState, type VaultRef } from '@sdk';

export const SECRET_MANAGER_KEY = ['secret-manager'] as const;

const EMPTY: SecretVaultList = { vaults: {}, rows: [], global: null, active: null };

/**
 * A project's secret manager — its vaults described, the global one and the one in use — as one cache entry
 * per project, shared by every surface. One request; it runs no manager, so reading it never raises an
 * unlock prompt.
 */
export function useSecretManager(projectId: string | null, options?: { enabled?: boolean }) {
  const query = useQuery({
    queryKey: [...SECRET_MANAGER_KEY, projectId ?? ''],
    queryFn: () => credentialsService.vaultList(projectId as string),
    enabled: !!projectId && options?.enabled !== false,
  });
  return { ...query, data: query.data ?? EMPTY };
}

/** Its own root, not under `SECRET_MANAGER_KEY`: a change to the vault list must not re-ask every manager. */
const accessKey = (projectId: string, vault: VaultRef) => ['vault-access', projectId, vault.scope, vault.name] as const;

/**
 * Whether one vault's access is open on this computer, with a `change` that opens or closes it. The status
 * read asks nothing of the person. It goes stale fast, because a manager seals itself (a timeout, a locked
 * app) without telling anyone.
 */
export function useVaultAccess(projectId: string | null, vault: VaultRef | null, options?: { enabled?: boolean }) {
  const qc = useQueryClient();
  const on = !!projectId && !!vault;
  const query = useQuery({
    queryKey: on ? accessKey(projectId, vault) : ['vault-access'],
    queryFn: () => credentialsService.vaultAccess(projectId as string, vault as VaultRef),
    enabled: on && options?.enabled !== false,
    staleTime: 15_000,
  });
  const change = useCallback(
    async (to: 'open' | 'close') => {
      if (!projectId || !vault) return;
      qc.setQueryData<VaultAccessState>(accessKey(projectId, vault), await credentialsService.vaultAccess(projectId, vault, to));
    },
    [qc, projectId, vault],
  );
  return { access: query.data ?? null, loading: query.isFetching, change };
}

/** Re-read the secret manager everywhere it is shown — after a vault, the default or the global one changed. */
export function useRefreshSecretManager() {
  const qc = useQueryClient();
  return useCallback(() => qc.invalidateQueries({ queryKey: SECRET_MANAGER_KEY }), [qc]);
}

/**
 * Whether one cloud's command line is signed in on this computer, with a `change` that signs it in or out.
 * Like a vault's access it asks nothing of the person and goes stale fast: a sign-in expires by itself.
 */
export function useCloudAccess(driver: CloudDriver) {
  const qc = useQueryClient();
  const id = String(driver.id);
  const query = useQuery({ queryKey: ['cloud-access', id], queryFn: () => driver.access(), staleTime: 15_000 });
  const change = useCallback(
    async (to: 'login' | 'logout') => {
      qc.setQueryData<CloudAccessState>(['cloud-access', id], await (to === 'login' ? driver.login() : driver.logout()));
    },
    [qc, id, driver],
  );
  const linkBrowser = useCallback(
    async (browser: string) => {
      qc.setQueryData<CloudAccessState>(['cloud-access', id], await driver.linkBrowser(browser));
    },
    [qc, id, driver],
  );
  return { access: query.data ?? null, loading: query.isFetching, change, linkBrowser };
}
