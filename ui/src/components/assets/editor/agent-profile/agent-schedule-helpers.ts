import { useCallback, useMemo } from 'react';
import { useLingui } from '@lingui/react/macro';
import { useQueryClient } from '@tanstack/react-query';
import type { AutomationSummary, TypeId } from '@sdk';
import type { ScheduleDescribeLabels } from '@src/components/cron-view/describe-schedule';
import { useAutomations } from '@src/hooks/automations/useAutomations';

/** An overview schedule row's timing and prompt — what the list and the form show. */
export function scheduleOf(row: AutomationSummary) {
  const schedule = row.when.schedule;
  return {
    expr: schedule?.expr,
    sched_trigger_type: schedule?.sched_type ?? 'cron',
    timezone: schedule?.timezone ?? null,
    prompt: row.then.find((p) => p.kind === 'run_agent')?.prompt ?? '',
  };
}

/** Every schedule that runs this agent, on any place — the overview's schedule rows whose `agent_type_id` is
 *  this agent (each carries its place and source; the hub's are among them). */
export function useAgentSchedules(agentTypeId: TypeId) {
  const { data: overview = [], isLoading } = useAutomations({ poll: false });
  const client = useQueryClient();
  const key = agentTypeId.toString();
  const schedules = useMemo(
    () => overview.filter((a) => a.kind === 'schedule' && a.agent_type_id === key),
    [overview, key],
  );
  // Polled only while this agent has schedules: their rows show run state ("ran N×", next run) that a
  // scheduled fire changes server-side. Same query, so this observer just adds the interval.
  useAutomations({ enabled: schedules.length > 0 });
  const refetch = useCallback(() => client.invalidateQueries({ queryKey: ['automations', 'overview'] }), [client]);
  return { schedules, isLoading, refetch };
}

/** How a schedule's timing is said ("Daily at 09:00"). */
export function useScheduleLabels(): ScheduleDescribeLabels {
  const { t } = useLingui();
  return useMemo<ScheduleDescribeLabels>(
    () => ({
      once: (when) => t`Once at ${when}`,
      daily: (time) => t`Daily at ${time}`,
      weekly: (day, time) => t`${day} at ${time}`,
      monthly: (day, time) => t`Day ${day} of each month at ${time}`,
      every: (interval) => t`Every ${interval}`,
      cron: (expr) => t`Cron ${expr}`,
    }),
    [t],
  );
}
