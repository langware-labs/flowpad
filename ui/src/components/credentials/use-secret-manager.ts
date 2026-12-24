import { useCallback, useEffect } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { CLOUD_DRIVER_CHANGED_TAG, credentialsService, type CloudAccessState, type CloudDriver, type SecretVaultList, type VaultRef } from '@sdk';
import { useOnTag } from '@sdk/react/hooks';

export const SECRET_MANAGER_KEY = ['secret-manager'] as const;

const EMPTY: SecretVaultList = { vaults: {}, rows: [], global: null, active: null };

/**
 * A project's secret manager — its vaults described with their access as last known, the global one and the one
 * in use — as one cache entry per project, shared by every surface. One request; it runs no manager, so reading
 * it never raises an unlock prompt. Read again whenever the backend says a vault changed, whoever changed it.
 */
export function useSecretManager(projectId: string | null, options?: { enabled?: boolean }) {
  const enabled = !!projectId && options?.enabled !== false;
  const query = useQuery({
    queryKey: [...SECRET_MANAGER_KEY, projectId ?? ''],
    queryFn: () => credentialsService.vaultList(projectId as string),
    enabled,
  });
  const refresh = useRefreshSecretManager();
  useEffect(() => (enabled ? credentialsService.onVaultsChanged(() => void refresh()) : undefined), [enabled, refresh]);
  return { ...query, data: query.data ?? EMPTY };
}

/**
 * Ask a vault's manager where it stands (nothing the person sees), and `change` to open or seal it. Every answer
 * lands in `useSecretManager`, the one place a state is read from. A manager seals itself without telling anyone,
 * so each mount asks again; `ask: false` leaves what is known alone.
 */
export function useVaultAccess(projectId: string | null, vault: VaultRef | null, ask: boolean) {
  const refresh = useRefreshSecretManager();
  const { name, scope } = vault ?? {};
  const change = useCallback(
    async (to: '' | 'open' | 'close') => {
      if (!projectId || !name || !scope) return;
      await credentialsService.vaultAccess(projectId, { name, scope }, to);
      await refresh();
    },
    [projectId, name, scope, refresh],
  );
  const { isFetching } = useQuery({
    queryKey: ['vault-access', projectId ?? '', scope ?? '', name ?? ''],
    queryFn: () => change('').then(() => true),
    enabled: !!projectId && !!vault && ask,
    staleTime: 0,
  });
  return { asking: isFetching, change };
}

/** Re-read the secret manager everywhere it is shown — after a vault, the default or the global one changed. */
export function useRefreshSecretManager() {
  const qc = useQueryClient();
  return useCallback(() => qc.invalidateQueries({ queryKey: SECRET_MANAGER_KEY }), [qc]);
}

/**
 * Whether one cloud's command line is signed in on this computer, with a `change` that signs it in or out.
 * Like a vault's access it asks nothing of the person and goes stale fast: a sign-in expires by itself. Asked
 * again when any window changes it, and on coming back to this one (a `gcloud auth login` in a terminal).
 */
export function useCloudAccess(driver: CloudDriver) {
  const qc = useQueryClient();
  const id = String(driver.id);
  const query = useQuery({ queryKey: ['cloud-access', id], queryFn: () => driver.access(), staleTime: 15_000 });
  const askAgain = useCallback(() => void qc.invalidateQueries({ queryKey: ['cloud-access', id] }), [qc, id]);
  useOnTag(CLOUD_DRIVER_CHANGED_TAG, askAgain);
  useEffect(() => {
    window.addEventListener('focus', askAgain);
    return () => window.removeEventListener('focus', askAgain);
  }, [askAgain]);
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
