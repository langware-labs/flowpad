import { AgentMode, Deployment } from '@sdk';
import { Trans } from '@lingui/react/macro';
import type { ReactNode } from 'react';

import { FundedBy } from '@src/components/assets/editor/agent-profile/deployment/DeploymentFunding';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import type { ItemCardValue } from '@src/components/items/ItemCard';
import { deploymentRowState } from '@src/components/items/item-state';
import { roleOf } from '@src/components/items/role';

import { DeploymentContextLine } from './DeploymentContext';

/** Who uses a deployment, in the publish dialog's words. Null where nobody chose: no agent answers there, or it is this computer. */
export function deploymentMode(d: Deployment): ReactNode {
  if (d.isLocal || !d.main_agent_id) return null;
  if (d.agent_mode === AgentMode.Private) return <Trans>Private</Trans>;
  return d.agent_mode === AgentMode.Shared ? <Trans>Shared</Trans> : null;
}

/** How a deployment reads on a card, on its agent's page and among the hub's items alike. */
export function deploymentCard(d: Deployment): ItemCardValue {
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
    chips: [deploymentMode(d), d.target.provider, d.environment].filter(Boolean),
    at: { date: d.updated_date },
  };
}
