/**
 * What a deploy sends of the values typed before it starts, and what its refusal carries — shared by the cloud
 * machine dialog and "Your own machine".
 */
import { Deployment, type AgentReadiness, type AgentRequirement, type IDeployment } from '@sdk';

import { describeApiError } from '@src/lib/error-message';

/** What was typed, by credential; a blank field is left out, so it keeps the value already stored. */
export function typedValues(needs: AgentRequirement[], typed: Record<string, string>) {
  const entries = needs.flatMap((need) => {
    const given = need.vars.filter((name) => typed[name]).map((name) => [name, typed[name]]);
    if (need.kind === 'variable' && typed[need.name]) return [[need.name, { [need.name]: typed[need.name] }]];
    return need.kind === 'credential' && given.length ? [[need.name, Object.fromEntries(given)]] : [];
  });
  return entries.length ? (Object.fromEntries(entries) as Record<string, Record<string, string>>) : undefined;
}

export interface NotReadyRefusal {
  readiness: AgentReadiness;
  deployment: Deployment;
}

/** The planned placement and what it lacks, when *error* is the readiness gate's refusal (409 `not_ready`). */
export function notReadyOf(error: unknown): NotReadyRefusal | null {
  if (describeApiError(error).code !== 'not_ready') return null;
  const data = (error as { response?: { data?: { data?: { readiness?: AgentReadiness; deployment?: IDeployment } } } })
    .response?.data?.data;
  return data?.readiness && data.deployment
    ? { readiness: data.readiness, deployment: new Deployment(data.deployment) }
    : null;
}
