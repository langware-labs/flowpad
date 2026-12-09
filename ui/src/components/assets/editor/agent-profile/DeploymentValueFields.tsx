/**
 * What a deploy asks for before it starts, and what its refusal carries — shared by the cloud machine dialog and
 * "Your own machine".
 */
import { Deployment, type AgentReadiness, type AgentRequirement, type IDeployment } from '@sdk';
import { Trans } from '@lingui/react/macro';

import { Input } from '@src/components/ui/input';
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

/** A field per value the machine needs; a need no field fills is named. Nothing when it needs nothing. */
export function DeploymentValueFields({
  needs,
  typed,
  onType,
  disabled,
}: {
  needs: AgentRequirement[];
  typed: Record<string, string>;
  onType: (name: string, value: string) => void;
  disabled: boolean;
}) {
  if (needs.length === 0) return null;
  return (
    <div className="flex flex-col gap-1" data-testid="new-deployment-needs">
      <p className="text-xs text-muted-foreground">
        <Trans>What the machine needs. Leave a field empty to keep the value it already has.</Trans>
      </p>
      {needs.flatMap((need) => {
        const names = need.kind === 'variable' ? [need.name] : need.kind === 'credential' ? need.vars : [];
        return names.length > 0
          ? names.map((name) => (
              <Input
                key={name}
                type="password"
                autoComplete="off"
                className="h-7 font-mono text-xs"
                placeholder={name}
                aria-label={name}
                value={typed[name] ?? ''}
                disabled={disabled}
                onChange={(e) => onType(name, e.target.value)}
                data-testid={`new-deployment-value-${name}`}
              />
            ))
          : [
              <p key={need.name} className="font-mono text-xs text-muted-foreground">
                {need.kind === 'tool' ? `${need.name} — ${need.why}` : need.name}
              </p>,
            ];
      })}
    </div>
  );
}
