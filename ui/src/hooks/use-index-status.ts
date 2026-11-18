import { useCallback } from 'react';
import { LazyAsset } from '@sdk/lazy';
import { useLazyAsset } from '@sdk/react/hooks/useLazyAsset';
import type { ScopeFilter } from '@sdk/utils/scope-filter';
import type { IndexStatus } from '@sdk/lazy/assets';
export type { IndexStatus, IndexStatusPerType } from '@sdk/lazy/assets';

export type IndexStatusState =
  | { phase: 'loading' }
  | { phase: 'error'; error: Error }
  | { phase: 'ready'; status: IndexStatus };
export interface UseIndexStatusResult { state: IndexStatusState; refresh: () => void }

export function useIndexStatus(scope?: ScopeFilter): UseIndexStatusResult {
  const { data, error, reload } = useLazyAsset(LazyAsset.IndexStatus, { scope }, { priority: 'background' });
  const refresh = useCallback(() => { void reload().catch(() => {}); }, [reload]);
  const state: IndexStatusState = data ? { phase: 'ready', status: data } :
    error ? { phase: 'error', error } : { phase: 'loading' };
  return { state, refresh };
}
