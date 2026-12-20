/**
 * What pays for a deployment's turns — the hub's own answer (`deployment/<id>/funding`): its allocation
 * (a sub-endpoint of a budget), a shared budget or its owner's default, the size it runs and the model
 * that size is, and why the next turn would be refused. A refusal is never a silent empty state: the
 * deployment's page says it above its tabs (`useFundingProblem`).
 */
import type { Agent, AgentTokenAllocation, Deployment, DeploymentFunding, Project } from '@sdk';
import { Trans, useLingui } from '@lingui/react/macro';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { useEffect, useState } from 'react';

import { SettingsGroup, SettingsLine } from '@src/components/settings/settings-card';
import { Button } from '@src/components/ui/button';
import { errorMessage } from '@src/lib/error-message';

import { openLlmEndpoint } from '@src/components/llm-endpoints/llm-endpoints-pointer';
import { cn } from '@src/lib/utils';
import { notify } from '@src/notifications';
import { useDockNavigation } from '@src/navigation/useDockNavigation';

import { useLlmEndpointChain } from '@src/components/llm-endpoints/use-llm-endpoints';
import { endpointIdFromTypeId } from '@src/components/llm-endpoints/llm-endpoints-pointer';

import { useModelSizes } from '../AgentModelSizeField';
import {
  allocationFromChain,
  TokenAllocationField,
  tokenAllocationComplete,
  useTokenAllocationProblem,
} from '../TokenAllocationField';

export function useDeploymentFunding(deployment: Deployment | null | undefined) {
  return useQuery({
    queryKey: ['deployment', deployment?.id, 'funding'],
    queryFn: () => (deployment as Deployment).funding(),
    enabled: !!deployment?.id,
    staleTime: 30_000,
  });
}

function sourceLabel(funding: DeploymentFunding, ownerDefault: string): string {
  if (funding.kind === 'default') return `${funding.name} (${ownerDefault})`;
  return funding.name || funding.endpoint_typeid;
}

/** One line for a list cell: who pays, and a red dot when it cannot. */
export function FundedBy({ deployment }: { deployment: Deployment }) {
  const { t } = useLingui();
  const { data } = useDeploymentFunding(deployment);
  if (!data) return <span className="text-muted-foreground">—</span>;
  return (
    <span
      className={cn('block truncate', data.exhausted ? 'text-destructive' : 'text-foreground')}
      title={data.exhausted || undefined}
      data-testid={`funded-by-${deployment.id}`}
    >
      {data.kind === 'none' ? t`No funding` : sourceLabel(data, t`owner default`)}
    </span>
  );
}

/** Why its next turn would be refused, in one sentence; null while it can pay. */
export function useFundingProblem(deployment: Deployment | null | undefined): { text: string; reason: string } | null {
  const { t } = useLingui();
  const { data, error } = useDeploymentFunding(deployment);
  const reason = error ? errorMessage(error, String(error)) : (data?.exhausted ?? '');
  if (!reason) return null;
  // The hub's reason names the limit ("limit 'cost_usd_total' exceeded on …"): a used-up budget, in words.
  return /\bexceeded\b/.test(reason)
    ? { text: t`The budget is used up. It cannot answer new messages.`, reason }
    : { text: t`It cannot answer new messages: ${reason}`, reason };
}

/** The Model and budget group of a deployment's Settings: the size it runs, the model that is, and who pays. */
export function DeploymentFundingCard({
  project,
  agent,
  deployment,
}: {
  project: Project;
  /** Its main agent, when it has one. */
  agent: Agent | null;
  deployment: Deployment;
}) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const { labelOf } = useModelSizes();
  const { data, error } = useDeploymentFunding(deployment);
  const problem = useFundingProblem(deployment);
  const [editing, setEditing] = useState(false);

  if (!data && !error) return null;
  const size = data?.size ?? agent?.model;
  return (
    <SettingsGroup title={<Trans>Model and budget</Trans>} testId="deployment-funding">
      <SettingsLine
        label={size ? labelOf(size) : t`Whatever the budget gives`}
        sub={
          <>
            {data?.model && (
              <span data-testid="deployment-funding-model">
                {data.model}
                {data.kind !== 'none' && ', '}
              </span>
            )}
            {data && data.kind !== 'none' && (
              <Trans>
                paid from{' '}
                <button
                  type="button"
                  className="underline-offset-2 hover:underline"
                  onClick={() => data.endpoint_typeid && openLlmEndpoint(navigation, data.endpoint_typeid)}
                  data-testid="deployment-funding-source"
                >
                  {sourceLabel(data, t`owner default`)}
                </button>
              </Trans>
            )}
            {problem && (
              <span className="block text-destructive" data-testid="deployment-funding-problem">
                {problem.reason}
              </span>
            )}
          </>
        }
        below={
          editing && (
            <AllocationEditor
              project={project}
              agent={agent}
              deployment={deployment}
              funding={data ?? null}
              onClose={() => setEditing(false)}
            />
          )
        }
      >
        {!editing && (
          <Button
            variant="outline"
            size="sm"
            onClick={() => setEditing(true)}
            data-testid="deployment-change-allocation"
          >
            <Trans>Change</Trans>
          </Button>
        )}
      </SettingsLine>
    </SettingsGroup>
  );
}

/** Give the deployment its own sub-budget (or a new one): a source, a daily cap and a size or model. */
function AllocationEditor({
  project,
  agent,
  deployment,
  funding,
  onClose,
}: {
  project: Project;
  agent: Agent | null;
  deployment: Deployment;
  funding: DeploymentFunding | null;
  onClose: () => void;
}) {
  const { t } = useLingui();
  const queryClient = useQueryClient();
  const [value, setValue] = useState<AgentTokenAllocation | null>(null);
  // The editor opens on the allocation the deployment HAS: until it is read, nothing is shown or saved —
  // an unseeded `null` would read as "unchecked" and saving it would drop the allocation.
  const [seeded, setSeeded] = useState(false);
  const [busy, setBusy] = useState(false);
  const problem = useTokenAllocationProblem(value);
  const own = funding?.kind === 'allocation';
  const chain = useLlmEndpointChain(
    own && funding.endpoint_typeid ? endpointIdFromTypeId(funding.endpoint_typeid) : undefined,
  );

  useEffect(() => {
    if (seeded || !funding) return;
    if (own && !chain.data && !chain.error) return;
    setValue(allocationFromChain(chain.data, funding));
    setSeeded(true);
  }, [seeded, funding, own, chain.data, chain.error]);

  const save = async () => {
    setBusy(true);
    try {
      // Names this deployment: without its id the hub plans a new one and this one keeps its old allocation.
      await project.planDeployment({
        environment: deployment.environment,
        provider: deployment.target.provider,
        tokenAllocation: value,
        deploymentId: deployment.id,
        mainAgentId: deployment.main_agent_id,
      });
      notify.success({ title: value ? t`Allocation saved` : t`Back on the owner's default` });
      onClose();
      await queryClient.invalidateQueries({ queryKey: ['deployment', deployment.id, 'funding'] });
    } catch (e) {
      notify.error({ title: t`Could not change the allocation`, message: errorMessage(e, '') });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="w-full space-y-2 pt-2" data-testid="deployment-allocation-editor">
      {!seeded ? (
        <span className="text-xs text-muted-foreground" data-testid="deployment-allocation-loading">
          <Trans>Reading the current allocation…</Trans>
        </span>
      ) : (
        <TokenAllocationField
          project={project}
          mainAgent={agent}
          environment={deployment.environment}
          provider={deployment.target.provider}
          deploymentId={deployment.id}
          value={value}
          onChange={setValue}
          disabled={busy}
        />
      )}
      <div className="flex justify-end gap-2">
        <Button variant="ghost" size="sm" onClick={onClose} disabled={busy}>
          <Trans>Cancel</Trans>
        </Button>
        <Button
          size="sm"
          onClick={() => void save()}
          disabled={busy || !seeded || !!problem || (value !== null && !tokenAllocationComplete(value))}
          data-testid="deployment-allocation-save"
        >
          {busy ? '…' : t`Save`}
        </Button>
      </div>
    </div>
  );
}
