import { type Agent, type Deployment, type PublicDeploymentsState, AgentMode } from '@sdk';
import { isHubOnly } from '@sdk/utils/hub-runtime';
import { Trans, useLingui } from '@lingui/react/macro';
import { Loader2, Server, Ticket } from 'lucide-react';
import { useEffect, useState } from 'react';

import { StatePill } from '@src/components/items/ItemCard';
import { CloudDeploymentRow, LocalDeploymentRow, RowShell } from '@src/components/project-deployments/DeploymentRow';
import { useDockNavigation } from '@src/navigation/useDockNavigation';

import { providerIcon, useAgentChannels } from '@src/components/agent-resources/AgentWebhooksSection';
import { isPublicPlace, useAgentPlaces } from './use-agent-places';
import { deployAgentProject } from './run-here';
import { AgentPeopleList } from './AgentPeopleList';

interface AgentPlacesColumnProps {
  agent: Agent;
  /** Open the agent's invite codes (their one row in this list). */
  onOpenInvite?: () => void;
}

/**
 * Where the agent answers — every deployment it is the main agent of, this computer first — each a link to
 * that deployment's page in its PROJECT's Deployments, where it is run. A deployment belongs to its
 * project; the agent page only shows where it is main.
 */
export function AgentPlacesColumn({ agent, onOpenInvite }: AgentPlacesColumnProps) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const { places, reload } = useAgentPlaces(agent);
  // The hub answers what is wired to the agent (links, connections) in one read.
  const wired = useAgentChannels(agent);
  const hub = isHubOnly();
  const visible = (places ?? []).filter((p) => !isPublicPlace(p.deployment));
  // The invite deployment is ONE row: its machines live inside it, never as rows of their own.
  const [invites, setInvites] = useState<PublicDeploymentsState | null>(null);
  useEffect(() => {
    let live = true;
    agent
      .publicDeployments()
      .then((s) => live && setInvites(s))
      .catch(() => live && setInvites(null));
    return () => {
      live = false;
    };
  }, [agent]);
  const invite = invites?.settings?.allow_visitor_deployment ? invites : null;
  const inviteRow = invite && (
    <RowShell
      Icon={Ticket}
      name={t`Invite codes`}
      state={<StatePill state="running" label={t`On`} />}
      sub={[
        invite.settings?.max_deployments
          ? t`${invite.deployments.length} of ${invite.settings.max_deployments} machines in use`
          : t`${invite.deployments.length} machines in use`,
        invite.settings?.cap_usd != null ? t`$${invite.settings.cap_usd} per person` : null,
      ]
        .filter(Boolean)
        .join(' · ')}
      onOpen={onOpenInvite}
      testId="agent-invite-row"
    />
  );
  const hubRows = (wired?.deployments ?? []).filter((d) => !isPublicPlace(d));
  const openPage = (deployment: Deployment) => {
    const pointer = deployment.projectPagePointer;
    if (pointer) navigation.openDock(pointer);
  };

  const local = visible.find((p) => p.is_local)?.deployment ?? null;
  const cloud = visible.filter((p) => !p.is_local);
  // The agent runs on this computer as its project's main agent: with no project, or on the hub, there is no switch.
  const projectId = hub ? null : agent.project_id;
  const isPrivate = wired?.deployments.some((d) => d.agent_mode === AgentMode.Private);

  return (
    <section className="flex flex-col gap-3" aria-label={t`Deployments`} data-testid="agent-places">
      {places === null ? (
        <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />
      ) : projectId || inviteRow || visible.length > 0 || hubRows.length > 0 ? (
        <ul className="flex flex-col divide-y rounded-md border" data-testid="agent-places-list">
          {projectId && (
            <LocalDeploymentRow
              deploy={(opts) => deployAgentProject(agent, opts)}
              local={local}
              mainAgentId={agent.id}
              onOpen={() => local && openPage(local)}
              onChanged={reload}
            />
          )}
          {cloud.map(({ deployment }) => (
            <CloudDeploymentRow
              key={deployment.id}
              deployment={deployment}
              onOpen={deployment.projectPagePointer ? () => openPage(deployment) : undefined}
              onChanged={reload}
            />
          ))}
          {/* The hub's own page: its deployments as the hub answers them, when no row of theirs is readable here. */}
          {hub &&
            cloud.length === 0 &&
            hubRows.map((d) => (
              <RowShell
                key={d.typeid}
                Icon={Server}
                name={d.node_typeid ? t`Cloud machine` : t`No machine yet`}
                testId={`agent-hub-deployment-${d.typeid}`}
              />
            ))}
          {inviteRow}
        </ul>
      ) : isPrivate ? null : (
        <span className="text-xs text-muted-foreground" data-testid="agent-places-empty">
          <Trans>Not deployed yet. It runs nowhere until you deploy it.</Trans>
        </span>
      )}
      {isPrivate && wired && <AgentPeopleList people={wired.people ?? []} />}
      {wired && (wired.webhooks.length > 0 || wired.connections.length > 0) && (
        <div className="flex flex-col gap-1.5" data-testid="agent-wiring">
          <h3 className="text-xs font-semibold text-muted-foreground">
            <Trans>Webhooks & connections</Trans>
          </h3>
          <ul className="flex flex-col divide-y rounded-md border">
            {wired.webhooks.map((hook) => {
              const Icon = providerIcon(hook.provider);
              return (
                <li
                  key={hook.id}
                  className="flex items-center gap-2 px-3 py-2 text-sm"
                  data-testid={`agent-webhook-${hook.id}`}
                >
                  <Icon className="h-4 w-4 shrink-0" />
                  <span className="min-w-0 flex-1 truncate">
                    {hook.sender ? `${hook.provider} · ${hook.sender}` : hook.provider}
                  </span>
                  <span className="shrink-0 text-xs text-muted-foreground">
                    {hook.status === 'active'
                      ? t`Linked`
                      : hook.status === 'pending'
                        ? t`Waiting for the link`
                        : t`Lapsed`}
                  </span>
                </li>
              );
            })}
            {[...new Set(wired.connections.map((c) => c.provider))].map((provider) => {
              const Icon = providerIcon(provider);
              return (
                <li
                  key={`c-${provider}`}
                  className="flex items-center gap-2 px-3 py-2 text-sm"
                  data-testid={`agent-connection-${provider}`}
                >
                  <Icon className="h-4 w-4 shrink-0" />
                  <span className="min-w-0 flex-1 truncate">{t`${provider} connection`}</span>
                  <span className="shrink-0 text-xs text-muted-foreground">{t`Its machine may use it`}</span>
                </li>
              );
            })}
          </ul>
        </div>
      )}
    </section>
  );
}
