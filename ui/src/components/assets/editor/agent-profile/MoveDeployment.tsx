/**
 * An agent runs on one machine of its deployment: deploying it to another asks to MOVE that deployment — shared by
 * the cloud machine dialog and "Your own machine".
 */
import { type Agent, ComputeNode, ComputeProviderType, Deployment, MoveSharing, type Project, AgentMode } from '@sdk';
import { Trans, useLingui } from '@lingui/react/macro';

import { ConfirmDialog } from '@src/components/ui/confirm-dialog';

import { isPublicPlace } from './use-agent-places';

export interface DeploymentMove {
  deploymentId: string;
  /** The machine it runs on now, by name. */
  machine: string;
  /** It comes to the person's own machine with its public link or invite codes open: they say what becomes of them. */
  openByLink?: boolean;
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

/** Whether anyone can open this deployment by the agent's public link or an invite code. Not known (not theirs to
 *  read, or the hub did not answer) is no: the hub refuses the move then, and says why. */
export async function isOpenByLink(agent: Agent, deploymentId: string): Promise<boolean> {
  const settings = await agent.publicDeployments().then(
    (state) => state.settings,
    () => null,
  );
  return !!settings?.allow_visitor_deployment && settings.deployment_id === deploymentId;
}

export function MoveDeploymentDialog({
  agentName,
  move,
  onConfirm,
  onClose,
}: {
  agentName: string;
  move: DeploymentMove | null;
  onConfirm: (move: DeploymentMove, sharing?: MoveSharing) => void;
  onClose: () => void;
}) {
  const { t } = useLingui();
  const machine = move?.machine ?? '';
  const openByLink = !!move?.openByLink;
  return (
    <ConfirmDialog
      open={!!move}
      onOpenChange={(next) => !next && onClose()}
      title={t`${agentName} already runs on ${machine}. Move it here?`}
      description={t`Its schedules, stored values and conversations stay. ${machine} is cleaned only once the new machine is running.`}
      confirmLabel={openByLink ? t`Move and keep them` : t`Move`}
      alternative={
        openByLink
          ? { label: t`Move and revoke them`, onConfirm: () => move && onConfirm(move, MoveSharing.Close) }
          : undefined
      }
      cancelLabel={t`Cancel`}
      onConfirm={() => move && onConfirm(move, openByLink ? MoveSharing.Keep : undefined)}
      testId="move-deployment"
    >
      {openByLink && (
        <p className="text-sm" data-testid="move-deployment-sharing">
          <Trans>
            Its public link or invite codes are open. Keep them, and whoever has one enters your own machine and can use
            its files and terminal as you do. Revoke them, and they stop working; you can share new ones later.
          </Trans>
        </p>
      )}
    </ConfirmDialog>
  );
}
