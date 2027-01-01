import type { AgenticProcess } from '@sdk';
import { useQuery } from '@tanstack/react-query';
import { useEffect } from 'react';
import { useLingui } from '@lingui/react/macro';

/** The worker owns this value. Never feed it back into a launch or a save. */
export function useCurrentModel(process: AgenticProcess | null) {
  const { t } = useLingui();
  const { data, isError, refetch } = useQuery({
    queryKey: ['current-model', process?.id, process?.worker_type, process?.session_id, process?.last_started_hash],
    enabled: !!process?.id,
    queryFn: () => process?.getCurrentModel() ?? null,
    // Native commands can change the model while the settings card is closed.
    staleTime: 0,
    refetchOnWindowFocus: true,
    retry: false,
  });

  useEffect(() => {
    if (!process?.id) return;
    return process.on(['status', 'restarted'], () => void refetch());
  }, [process, refetch]);

  const model = isError ? null : (data ?? null);
  return { model, defaultLabel: model ? t`Default(${model})` : t`Default` };
}
