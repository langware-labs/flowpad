import { AgentMode, Deployment } from '@sdk';
import { Trans } from '@lingui/react/macro';

import { FundedBy } from '@src/components/assets/editor/agent-profile/deployment/DeploymentFunding';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import type { ItemCardValue } from '@src/components/items/ItemCard';
import { deploymentRowState } from '@src/components/items/item-state';
import { roleOf } from '@src/components/items/role';

import { DeploymentContextLine } from './DeploymentContext';

/** How a deployment reads on a card, on its agent's page and among the hub's items alike. */
export function deploymentCard(d: Deployment): ItemCardValue {
  const mode =
    d.agent_mode === AgentMode.Private ? (
      <Trans>Private</Trans>
    ) : d.agent_mode === AgentMode.Shared && d.main_agent_id ? (
      <Trans>Shared</Trans>
    ) : null;
  return {
    title: d.name,
    icon: iconForType(Deployment.type),
    state: deploymentRowState(d),
    role: roleOf(d),
    description: (
      <span className="flex min-w-0 flex-col">
        <DeploymentContextLine deployment={d} />
        <FundedBy deployment={d} />
      </span>
    ),
    chips: [mode, d.target.provider, d.environment].filter(Boolean),
    at: { date: d.updated_date },
  };
}
