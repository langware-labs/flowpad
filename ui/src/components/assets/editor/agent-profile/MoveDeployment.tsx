/**
 * An agent runs on one machine of its deployment: deploying it to another asks to MOVE that deployment — shared by
 * the cloud machine dialog and "Your own machine".
 */
import { ComputeNode, ComputeProviderType, Deployment, type Project, AgentMode } from '@sdk';
import { useLingui } from '@lingui/react/macro';

import { ConfirmDialog } from '@src/components/ui/confirm-dialog';

import { isPublicPlace } from './use-agent-places';

export interface DeploymentMove {
  deploymentId: string;
  /** The machine it runs on now, by name. */
  machine: string;
}

/** Where a deploy is headed: the person's own machine, or a cloud machine of a provider. */
export type DeployTarget = { nodeId: string } | { provider: string };

/**
 * The deployment a deploy of this agent to *target* would move, or null when there is nothing to move: it already
 * runs on that machine (own) or that provider (cloud) and is redeployed there, or it runs nowhere else. A cloud
 * deploy only moves it off a person's own machine.
 */
export async function findDeploymentMove(
  project: Project,
  agentId: string,
  target: DeployTarget,
): Promise<DeploymentMove | null> {
  const placed = (await Deployment.forMainAgent(agentId)).filter(
    (d) =>
      d.parent_type_id === project.typeId.toString() &&
      d.computeNodeId &&
      !d.isLocal &&
      d.agent_mode !== AgentMode.Private &&
      !d.template_deployment_id &&
      !isPublicPlace(d),
  );
  const here = placed.some((d) =>
    'nodeId' in target ? d.computeNodeId === target.nodeId : d.target.provider === target.provider,
  );
  if (here) return null;
  const from =
    'nodeId' in target
      ? placed[0]
      : placed.find((d) => d.target.provider === (ComputeProviderType.USER_MACHINE as string));
  if (!from) return null;
  const node = await ComputeNode.fetchShared(from.computeNodeId as string);
  return { deploymentId: from.id, machine: node?.name || from.name };
}

export function MoveDeploymentDialog({
  agentName,
  move,
  onConfirm,
  onClose,
}: {
  agentName: string;
  move: DeploymentMove | null;
  onConfirm: (move: DeploymentMove) => void;
  onClose: () => void;
}) {
  const { t } = useLingui();
  const machine = move?.machine ?? '';
  return (
    <ConfirmDialog
      open={!!move}
      onOpenChange={(next) => !next && onClose()}
      title={t`${agentName} already runs on ${machine}. Move it here?`}
      description={t`Its schedules, stored values and conversations stay. ${machine} is cleaned only once the new machine is running.`}
      confirmLabel={t`Move`}
      cancelLabel={t`Cancel`}
      onConfirm={() => move && onConfirm(move)}
      testId="move-deployment"
    />
  );
}
