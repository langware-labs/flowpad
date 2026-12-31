import { LLMFundingKind, LLMSourceRefusal, type LLMFundingStatus, type LLMSource } from '@sdk';
import { useLingui } from '@lingui/react/macro';
import { useMemo, useState } from 'react';

import { formatUsd, usdLeft } from '@src/components/llm-endpoints/usage-math';
import { useHubRemaining } from '@src/components/llm-sources/use-hub-remaining';
import { endpointOf, useLlmSources, useSelectSource } from '@src/components/llm-sources/use-llm-sources';
import { visibleSources } from '@src/components/llm-sources/visible-sources';
import { errorMessage } from '@src/lib/error-message';

import { closeAsk, closeWizard, continueAfterChoice, type SourceAsk } from './token-source-store';

export interface Budget {
  source: LLMSource;
  name: string;
  /** "$12.40 left"; empty when the budget has no limit or was not read yet. */
  left: string;
}

export interface TokenSources {
  status: LLMFundingStatus | null;
  /** What pays now, null when nothing does. */
  current: LLMSource | null;
  /** The assistant's own login; absent for one that has none. */
  login?: LLMSource;
  /** One row per provider whose key this assistant can spend, stored or not. */
  keys: { source: LLMSource; provider: string }[];
  /** The person's own budgets with something left. */
  budgets: Budget[];
}

/** What one assistant could run on. */
export function useTokenSources(kind: string): TokenSources {
  const { t } = useLingui();
  const { status } = useLlmSources();
  const remaining = useHubRemaining(status, 'all');
  return useMemo(() => {
    const rows = visibleSources(status, kind);
    const kindOf = (source: LLMSource) => endpointOf(status, source)?.kind;
    const budgets = rows.flatMap((source) => {
      const usd = usdLeft(remaining[source.endpoint_typeid]);
      if (kindOf(source) !== LLMFundingKind.Hub || !source.eligible || usd === 0) return [];
      return [{ source, name: source.name, left: usd === undefined ? '' : t`${formatUsd(usd)} left` }];
    });
    return {
      status,
      current: status?.resolved[kind] ?? null,
      login: rows.find((source) => kindOf(source) === LLMFundingKind.Device),
      keys: rows
        .filter((s) => kindOf(s) === LLMFundingKind.ApiKey && s.reason_code !== LLMSourceRefusal.UnsupportedProvider)
        .map((source) => ({ source, provider: endpointOf(status, source)?.provider ?? '' }))
        // The assistant maker's own key first.
        .sort((a, b) => Number(b.provider === 'anthropic') - Number(a.provider === 'anthropic')),
      budgets,
    };
  }, [status, kind, remaining, t]);
}

/** Use a source for the asking project, then send what was waiting. `error` says why it was refused. */
export function useChoose(ask: SourceAsk) {
  const select = useSelectSource();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const choose = async (endpointTypeId: string) => {
    setBusy(true);
    setError('');
    try {
      await select.mutateAsync({ harness: ask.kind, endpointTypeId, projectId: ask.projectId });
      closeAsk();
      closeWizard();
      void continueAfterChoice(ask).catch(console.error);
    } catch (e) {
      setError(errorMessage(e, ''));
    } finally {
      setBusy(false);
    }
  };
  return { choose, busy, error, setError };
}
