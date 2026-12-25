import { useCallback, useEffect, useState, useSyncExternalStore } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import {
  CloudDriver,
  credentialsService,
  QueryRequest,
  SecretScope,
  type ActiveVault,
  type CloudAccessState,
  type CloudLink,
  type CloudLinkState,
  type SecretManagerInfo,
  type SecretVaultList,
  type VaultAccessChange,
  type VaultRef,
} from '@sdk';
import { useEntitiesQuery } from '@src/hooks/entity-hooks';
import { describeApiError } from '@src/lib/error-message';
import type { RowAct } from './access-look';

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

const NO_MANAGERS: SecretManagerInfo[] = [];

/** The secret managers installed here, by what each says of itself. */
export function useSecretManagers(options?: { enabled?: boolean }): SecretManagerInfo[] {
  const { data } = useQuery({
    queryKey: ['secret-managers'],
    queryFn: () => credentialsService.listManagers(),
    enabled: options?.enabled !== false,
    staleTime: 60_000,
  });
  return data ?? NO_MANAGERS;
}

/** Where in its manager a vault points: the 1Password vault, the cloud project. Its name when it has no such field. */
export function vaultPlace(vault: ActiveVault, manager: SecretManagerInfo | undefined): string {
  const place = manager?.choice_field ? vault.vault.config?.[manager.choice_field] : '';
  if (typeof place === 'string' && place) return place;
  return vault.scope === SecretScope.GLOBAL ? '' : vault.name;
}

/**
 * Ask a vault's manager where it stands (nothing the person sees), and `change` to open it, lock it, or stop an open
 * that runs. Every answer lands in `useSecretManager`, the one place a state is read from. A manager locks itself
 * without telling anyone, so each mount asks again; `ask: false` leaves what is known alone.
 */
export function useVaultAccess(projectId: string | null, vault: VaultRef | null, ask: boolean) {
  const refresh = useRefreshSecretManager();
  const { name, scope } = vault ?? {};
  const change = useCallback(
    async (to: VaultAccessChange) => {
      if (!projectId || !name || !scope) return null;
      const access = await credentialsService.vaultAccess(projectId, { name, scope }, to);
      await refresh();
      return access;
    },
    [projectId, name, scope, refresh],
  );
  useQuery({
    queryKey: ['vault-access', projectId ?? '', scope ?? '', name ?? ''],
    queryFn: () => change('').then(() => true),
    enabled: !!projectId && !!vault && ask,
    staleTime: 0,
  });
  return change;
}

/** Re-read the secret manager everywhere it is shown — after a vault, the default or the global one changed. */
export function useRefreshSecretManager() {
  const qc = useQueryClient();
  return useCallback(() => qc.invalidateQueries({ queryKey: SECRET_MANAGER_KEY }), [qc]);
}

/** What this window asked of a row, shown at once until the answer is on screen; and what did not work, and why. */
export function useActing() {
  const [acting, setActing] = useState<RowAct | null>(null);
  const [failed, setFailed] = useState<{ what: RowAct; why: string } | null>(null);
  const act = useCallback(async (what: RowAct, work: () => Promise<unknown>, otherwise: string) => {
    setActing(what);
    setFailed(null);
    try {
      await work();
    } catch (err) {
      setFailed({ what, why: describeApiError(err, otherwise).message });
    } finally {
      // Another may have begun since: a Cancel while an unlock runs.
      setActing((now) => (now === what ? null : now));
    }
  }, []);
  return { acting, failed, act };
}

// ── What a page on screen waits for: the footer's icon says so too. ──

const needed = new Map<string, number>();
const listeners = new Set<() => void>();
const keyOf = (vault: VaultRef) => `${vault.scope}:${vault.name}`;
const bump = (key: string, by: number) => {
  needed.set(key, (needed.get(key) ?? 0) + by);
  listeners.forEach((tell) => tell());
};

/** While mounted with `needs`, this page waits for `vault`. */
export function useNeedsVault(vault: VaultRef, needs: boolean) {
  const key = keyOf(vault);
  useEffect(() => {
    if (!needs) return;
    bump(key, 1);
    return () => bump(key, -1);
  }, [key, needs]);
}

/** A page on screen waits for `vault`. */
export function useVaultNeeded(vault: VaultRef | null): boolean {
  return useSyncExternalStore(
    (tell) => (listeners.add(tell), () => void listeners.delete(tell)),
    () => !!vault && (needed.get(keyOf(vault)) ?? 0) > 0,
  );
}

// ── Cloud accounts ──

const cloudDriversQuery = new QueryRequest({ type: CloudDriver.type, scope: [], name: 'cloud-drivers', query: null });

/** The cloud command lines this Flowpad knows, one per provider. */
export function useCloudDrivers(): CloudDriver[] {
  const { data = [] } = useEntitiesQuery<CloudDriver>(cloudDriversQuery);
  return data;
}

const cloudLinkKey = (projectId: string) => ['cloud-link', projectId];

/** The project's cloud project, one cache entry shared by the footer's menu and the project's page. */
export function useCloudLink(projectId: string): CloudLinkState['link'] {
  const { data } = useQuery({ queryKey: cloudLinkKey(projectId), queryFn: () => credentialsService.cloudLink(projectId) });
  return data?.link ?? null;
}

/** Link `projectId` to a cloud project, shown at once on every row that names it. */
export function useLinkCloud(projectId: string) {
  const qc = useQueryClient();
  return useCallback(
    async (link: CloudLink, asDefault: boolean) => {
      qc.setQueryData(cloudLinkKey(projectId), await credentialsService.setCloudLink(projectId, link, asDefault));
    },
    [qc, projectId],
  );
}

/** Accounts whose row is closed are asked again too when one changed, so a row that opens is right at once. For the
 *  footer, which is there as long as the window. */
export function useCloudNews() {
  const qc = useQueryClient();
  useEffect(
    () =>
      credentialsService.onCloudsChanged(
        () => void qc.invalidateQueries({ queryKey: ['cloud-access'], type: 'inactive', refetchType: 'all' }),
      ),
    [qc],
  );
}

/**
 * Whether one cloud's command line is signed in on this computer, with a `change` that signs it in or out, or stops a
 * sign-in that runs. Like a vault's access it asks nothing of the person and goes stale fast: a sign-in expires by
 * itself. Asked again when any window changes it, and on coming back to this one (a `gcloud auth login` in a terminal).
 */
export function useCloudAccess(driver: CloudDriver) {
  const qc = useQueryClient();
  const id = String(driver.id);
  const query = useQuery({ queryKey: ['cloud-access', id], queryFn: () => driver.access(), staleTime: 15_000 });
  const askAgain = useCallback(() => void qc.invalidateQueries({ queryKey: ['cloud-access', id] }), [qc, id]);
  useEffect(() => credentialsService.onCloudsChanged(askAgain), [askAgain]);
  useEffect(() => {
    window.addEventListener('focus', askAgain);
    return () => window.removeEventListener('focus', askAgain);
  }, [askAgain]);
  const change = useCallback(
    async (to: 'signIn' | 'signOut' | 'cancel') => {
      qc.setQueryData<CloudAccessState>(['cloud-access', id], await driver[to]());
    },
    [qc, id, driver],
  );
  const linkBrowser = useCallback(
    async (browser: string) => {
      qc.setQueryData<CloudAccessState>(['cloud-access', id], await driver.linkBrowser(browser));
    },
    [qc, id, driver],
  );
  return { access: query.data ?? null, askAgain, change, linkBrowser };
}
