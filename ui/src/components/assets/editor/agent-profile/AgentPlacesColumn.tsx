import { deploymentParticipant, type Agent, type PublicDeploymentsState, AgentMode } from '@sdk';
import { isHubOnly } from '@sdk/utils/hub-runtime';
import { Trans, useLingui } from '@lingui/react/macro';
import { ChevronRight, Loader2, Mail, MessageSquarePlus, Server, Ticket } from 'lucide-react';
import { useEffect, useState } from 'react';

import { deploymentState } from '@src/components/items/item-state';
import { Button } from '@src/components/ui/button';
import { NewConversationDialog } from '@src/components/new-conversation-dialog/NewConversationDialog';
import { cn } from '@src/lib/utils';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';

import { providerIcon, useAgentChannels } from '@src/components/agent-resources/AgentWebhooksSection';
import { AgentDeployWatch } from './AgentDeployWatch';
import { isPublicPlace, useAgentPlaces, type AgentPlace } from './use-agent-places';
import { usePlaceDisplay } from './use-place-display';
import { AgentPeopleList } from './AgentPeopleList';
import { useModeLabel } from './AgentAutoLaunchTab';

interface AgentPlacesColumnProps {
  agent: Agent;
  /** Open the agent's invite deployment (its one row in this list). */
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
  const display = usePlaceDisplay();
  const { places, reload } = useAgentPlaces(agent);
  // The hub answers what is wired to the agent (links, connections) in one read.
  const wired = useAgentChannels(agent);
  const hub = isHubOnly();
  // The place a new conversation is being opened with: its deployment is the conversation's member.
  const [talkingTo, setTalkingTo] = useState<AgentPlace | null>(null);
  const stateOf = usePlaceState();

  const modeLabel = useModeLabel();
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
    <li className="flex items-center">
      <button
        type="button"
        onClick={onOpenInvite}
        className="flex min-w-0 flex-1 items-center gap-3 px-3 py-2.5 text-start hover:bg-muted/60"
        data-testid="agent-invite-row"
      >
        <Ticket className="h-4 w-4 shrink-0 text-muted-foreground" />
        <span className="flex min-w-0 flex-1 flex-col">
          <span className="truncate text-sm">{t`Invite · ${agent.displayName || agent.name}`}</span>
          <span className="truncate text-xs text-muted-foreground">
            {[
              modeLabel(invite.settings?.mode ?? 'code'),
              invite.settings?.max_deployments
                ? t`${invite.deployments.length} of ${invite.settings.max_deployments} machines in use`
                : t`${invite.deployments.length} machines in use`,
              invite.settings?.cap_usd != null ? t`$${invite.settings.cap_usd} per user` : null,
            ]
              .filter(Boolean)
              .join(' · ')}
          </span>
        </span>
        <span className="shrink-0 text-xs text-muted-foreground">{t`On`}</span>
        <ChevronRight className="h-4 w-4 shrink-0 text-muted-foreground rtl:-scale-x-100" />
      </button>
    </li>
  );
  const hubRows = (wired?.deployments ?? []).filter((d) => !isPublicPlace(d));
  const openPage = (place: AgentPlace) => {
    const pointer = place.deployment.projectPagePointer;
    if (pointer) navigation.openDock(pointer);
  };

  return (
    <section className="flex flex-col gap-3" aria-labelledby="agent-deployments" data-testid="agent-places">
      <AgentDeployWatch agent={agent} reload={reload} />
      <h2 id="agent-deployments" className="text-sm font-semibold">
        <Trans>Deployments</Trans>
      </h2>
      {places === null ? (
        <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />
      ) : visible.length === 0 && hub && hubRows.length > 0 ? (
        <ul className="flex flex-col divide-y rounded-md border" data-testid="agent-hub-deployments">
          {inviteRow}
          {hubRows.map((d) => (
            <li key={d.typeid} className="flex items-center gap-2 px-3 py-2 text-sm">
              <Server className="h-4 w-4 shrink-0 text-muted-foreground" />
              <span className="min-w-0 flex-1 truncate">{d.node_typeid ? t`Cloud machine` : t`No machine yet`}</span>
            </li>
          ))}
        </ul>
      ) : visible.length === 0 && inviteRow ? (
        <ul className="flex flex-col divide-y rounded-md border" data-testid="agent-places-list">
          {inviteRow}
        </ul>
      ) : visible.length === 0 &&
        wired?.deployments.some((d) => d.agent_mode === AgentMode.Private) ? null : visible.length === 0 ? (
        <span className="text-xs text-muted-foreground" data-testid="agent-places-empty">
          <Trans>Not deployed yet — it runs nowhere until you launch it.</Trans>
        </span>
      ) : (
        <ul className="flex flex-col divide-y rounded-md border" data-testid="agent-places-list">
          {inviteRow}
          {visible.map((place) => {
            const { label, Icon } = display(place);
            return (
              <li key={place.deployment.id} className="flex items-center">
                <button
                  type="button"
                  onClick={() => openPage(place)}
                  className="flex min-w-0 flex-1 items-center gap-2 px-3 py-2 text-start hover:bg-muted/60"
                  data-testid={`agent-place-row-${place.deployment.id}`}
                >
                  <Icon className="h-4 w-4 shrink-0 text-muted-foreground" />
                  <span className="min-w-0 flex-1 truncate text-sm">{label}</span>
                  <span
                    className="shrink-0 text-xs text-muted-foreground"
                    data-testid={`agent-place-state-${place.deployment.id}`}
                  >
                    {stateOf(place)}
                  </span>
                </button>
                {/* What this place answers is read in the agent's stream inbox: one StreamInbox per agent, so every
                    row opens the same place — a sibling of the row button, never nested in it. */}
                {/* A conversation reaches the agent through the hub, which does not run this computer. */}
                {!place.is_local && (
                  <Button
                    variant="ghost"
                    size="icon"
                    className="shrink-0 text-muted-foreground"
                    onClick={() => setTalkingTo(place)}
                    aria-label={t`New conversation`}
                    title={t`New conversation`}
                    data-testid={`agent-place-new-conversation-${place.deployment.id}`}
                  >
                    <MessageSquarePlus className="h-4 w-4" />
                  </Button>
                )}
                <Button
                  variant="ghost"
                  size="icon"
                  className="me-1 shrink-0 text-muted-foreground"
                  onClick={() => navigation.openDock(DockPointer.forAgentStreamInbox(agent.id))}
                  aria-label={t`Open stream inbox`}
                  title={t`Open stream inbox`}
                  data-testid={`agent-place-stream-inbox-${place.deployment.id}`}
                >
                  <Mail className="h-4 w-4" />
                </Button>
              </li>
            );
          })}
        </ul>
      )}
      {wired?.deployments.some((d) => d.agent_mode === AgentMode.Private) && (
        <AgentPeopleList people={wired.people ?? []} />
      )}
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
      <NewConversationDialog
        open={talkingTo !== null}
        onClose={() => setTalkingTo(null)}
        initialParticipants={
          talkingTo
            ? [
                deploymentParticipant(
                  talkingTo.deployment.id,
                  `${agent.displayName || agent.name || ''} · ${talkingTo.deployment.name}`,
                ),
              ]
            : []
        }
      />
    </section>
  );
}

enum PlaceState {
  Paused = 'paused',
  NotStarted = 'not_started',
  On = 'on',
  Running = 'running',
}

function placeState(place: AgentPlace): PlaceState {
  if (deploymentState(place.deployment.status?.provider_state) === 'paused') return PlaceState.Paused;
  // Planned and never placed (a refused or not-yet-run deploy): no machine answers, so never "Running".
  if (!place.is_local && place.deployment.status?.provider_state === 'planned') return PlaceState.NotStarted;
  return place.is_local ? PlaceState.On : PlaceState.Running;
}

/** A place's state in one word, the same on every surface that lists places. */
function usePlaceState(): (place: AgentPlace) => string {
  const { t } = useLingui();
  const words: Record<PlaceState, string> = {
    [PlaceState.Paused]: t`Paused`,
    [PlaceState.NotStarted]: t`Not started`,
    [PlaceState.On]: t`On`,
    [PlaceState.Running]: t`Running`,
  };
  return (place) => words[placeState(place)];
}

/**
 * The Summary's view of where the agent runs: one line per cloud machine (its name and state) and how to talk
 * to it — a new conversation with that deployment, which the hub delivers to its machine.
 */
export function AgentSummaryPlaces({ agent, places }: { agent: Agent; places: AgentPlace[] }) {
  const display = usePlaceDisplay();
  const stateOf = usePlaceState();
  /** The deployment a new conversation is being opened with. */
  const [talkingTo, setTalkingTo] = useState<string | null>(null);
  return (
    <>
      <ul className="flex flex-col gap-2" data-testid="agent-summary-places">
        {places.map((place) => {
          const { label, Icon } = display(place);
          const running = placeState(place) === PlaceState.Running;
          return (
            <li
              key={place.deployment.id}
              className="flex flex-col gap-2 rounded-md border border-border px-3 py-2"
              data-testid={`agent-summary-place-${place.deployment.id}`}
            >
              <div className="flex items-center gap-2 text-sm">
                <span
                  className={cn('h-2 w-2 shrink-0 rounded-full', running ? 'bg-green-500' : 'bg-muted-foreground')}
                />
                <Icon className="h-4 w-4 shrink-0 text-muted-foreground" />
                <span className="min-w-0 truncate">{label}</span>
                <span className="shrink-0 text-xs text-muted-foreground">· {stateOf(place)}</span>
              </div>
              <div className="flex items-center gap-2 text-xs text-muted-foreground">
                <Trans>Talk to it</Trans>
                <Button
                  size="sm"
                  variant="outline"
                  className="h-7"
                  onClick={() => setTalkingTo(place.deployment.id)}
                  data-testid={`agent-summary-new-conversation-${place.deployment.id}`}
                >
                  <MessageSquarePlus className="me-1.5 h-3.5 w-3.5" />
                  <Trans>New conversation</Trans>
                </Button>
              </div>
            </li>
          );
        })}
      </ul>
      <NewConversationDialog
        open={!!talkingTo}
        onClose={() => setTalkingTo(null)}
        initialParticipants={
          talkingTo ? [deploymentParticipant(talkingTo, agent.displayName || agent.name || '')] : undefined
        }
      />
    </>
  );
}
