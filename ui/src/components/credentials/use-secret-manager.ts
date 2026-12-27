import { useCallback, useEffect, useState, useSyncExternalStore } from 'react';
import { useQuery, useQueryClient, type QueryClient } from '@tanstack/react-query';
import {
  CloudDriver,
  credentialsService,
  QueryRequest,
  type CloudAccessState,
  type CloudLink,
  type CloudLinkState,
  type CloudProvider,
  type SecretManagerInfo,
  type SecretVaultList,
  type VaultAccessChange,
  type VaultRef,
} from '@sdk';
import { useEntitiesQuery } from '@src/hooks/entity-hooks';
import { describeApiError } from '@src/lib/error-message';
import type { RowAct } from './access-look';
import type { MenuChoice } from './AccessRow';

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

/** The secret managers this Flowpad knows, by what each says of itself. */
export function useSecretManagers(options?: { enabled?: boolean }) {
  const query = useQuery({
    queryKey: ['secret-managers'],
    queryFn: () => credentialsService.listManagers(),
    enabled: options?.enabled !== false,
    staleTime: 60_000,
  });
  return { ...query, managers: query.data ?? NO_MANAGERS };
}

/** Install `manager`'s command line, then ask the row's state again. Throws why it did not. */
export async function installManager(manager: string, askAgain: () => unknown) {
  const { ok, detail } = await credentialsService.installManager(manager);
  await askAgain();
  if (!ok) throw new Error(detail);
}

/**
 * What a ⋯ entry offers to point at: a cloud's projects, else a manager's own vaults. Looked up when its list opens,
 * and kept while the person moves over the menu: each look runs the manager's command line.
 */
export function useChoices(
  of: { cloud: CloudProvider | ''; manager?: string; projectId?: string | null; account?: string },
  says: { none: string; failed: string },
) {
  const [opened, setOpened] = useState(false);
  const { data, error, refetch } = useQuery({
    queryKey: ['secret-manager-choices', of.cloud || of.manager, of.cloud ? '' : (of.projectId ?? ''), of.account ?? ''],
    queryFn: () =>
      of.cloud
        ? credentialsService.cloudProjects(of.cloud)
        : credentialsService.discoverManager(of.manager ?? '', of.projectId),
    enabled: opened,
    staleTime: 10_000,
    retry: false,
  });
  const choices: MenuChoice[] | null = error ? [] : data === undefined ? null : (data?.choices ?? []);
  const note = error
    ? describeApiError(error, says.failed).message
    : choices && !choices.length
      ? data?.detail || says.none
      : '';
  const onOpen = () => {
    setOpened(true);
    if (error) void refetch();
  };
  return { choices, note, onOpen };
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
  return useCallback(async () => {
    // A first read still under way may be from before the change, and would be taken for the answer to it.
    await qc.cancelQueries({ queryKey: SECRET_MANAGER_KEY, predicate: ({ state }) => state.data === undefined });
    await qc.invalidateQueries({ queryKey: SECRET_MANAGER_KEY });
  }, [qc]);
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
export function useCloudDrivers(options?: { enabled?: boolean }): CloudDriver[] {
  const { data = [] } = useEntitiesQuery<CloudDriver>(cloudDriversQuery, options);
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

const cloudAccessKey = (id: unknown) => ['cloud-access', String(id)];

const lastRead = new Map<string, symbol>();

/** `driver` changed: read what the backend now knows of it. Its command line is not run once more by every window.
 *  A read of an earlier change that answers late is dropped. */
async function readChanged(qc: QueryClient, driver: CloudDriver) {
  const id = String(driver.id);
  const read = Symbol();
  lastRead.set(id, read);
  try {
    const now = await driver.access(true);
    if (lastRead.get(id) === read) qc.setQueryData<CloudAccessState>(cloudAccessKey(id), now);
  } catch {
    // Still what it said before; the next time it is asked says it.
  }
}

/** Accounts whose row is closed are read again too when one changed, so a row that opens is right at once. For the
 *  footer, which is there as long as the window. */
export function useCloudNews(drivers: CloudDriver[]) {
  const qc = useQueryClient();
  useEffect(
    () =>
      credentialsService.onCloudsChanged(() => {
        for (const driver of drivers)
          if (qc.getQueryCache().find({ queryKey: cloudAccessKey(driver.id), type: 'inactive' })) void readChanged(qc, driver);
      }),
    [qc, drivers],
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
  const query = useQuery({ queryKey: cloudAccessKey(id), queryFn: () => driver.access(), staleTime: 15_000 });
  const askAgain = useCallback(() => void qc.invalidateQueries({ queryKey: cloudAccessKey(id) }, { cancelRefetch: false }), [qc, id]);
  useEffect(() => credentialsService.onCloudsChanged(() => void readChanged(qc, driver)), [qc, driver]);
  useEffect(() => {
    window.addEventListener('focus', askAgain);
    return () => window.removeEventListener('focus', askAgain);
  }, [askAgain]);
  const change = useCallback(
    async (to: 'signIn' | 'signOut' | 'cancel') => {
      qc.setQueryData<CloudAccessState>(cloudAccessKey(id), await driver[to]());
    },
    [qc, id, driver],
  );
  const linkBrowser = useCallback(
    async (browser: string) => {
      qc.setQueryData<CloudAccessState>(cloudAccessKey(id), await driver.linkBrowser(browser));
    },
    [qc, id, driver],
  );
  return { access: query.data ?? null, askAgain, change, linkBrowser };
}
