/** Where people can reach the agent: every message channel, connected or with its Connect. */
import { type Agent, type DataSource, type OnboardingChannel, TypeId } from '@sdk';
import { Trans, useLingui } from '@lingui/react/macro';
import { FlowIcon } from '@sdk/react/FlowIcon';
import { isHubOnly } from '@sdk/utils/hub-runtime';
import { Loader2 } from 'lucide-react';
import { useMemo, useState } from 'react';

import { UNREAD_CHANNELS, useAgentChannels } from '@src/components/agent-resources/AgentWebhooksSection';
import { DataSourceDialog } from '@src/components/data-sources/DataSourceDialog';
import { useSourceDelete } from '@src/components/data-sources/use-source-delete';
import { offerOf, type SourceChoice, useSourceSpecs } from '@src/components/data-sources/use-source-specs';
import { IconWithBadge } from '@src/components/graph-view/icons/IconWithBadge';
import { PROVIDER_TITLE } from '@src/components/inbound/inbound-model';
import { openSourceSetup } from '@src/components/setup-wizard/source-setup-store';
import { ChannelList, useAttachedChannels } from '@src/components/stream-inbox-view/AttachedChannelsBar';
import { Button } from '@src/components/ui/button';
import { ConfirmDialog } from '@src/components/ui/confirm-dialog';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { lucideByName } from '@src/lib/lucide-by-name';
import { OPTIONS } from '@src/pages/hub-home/first-agent/connect-options';

import { AgentConnectDialog } from './AgentConnectDialog';

export function AgentChannelsTab({ agent }: { agent: Agent }) {
  return isHubOnly() ? <WiredChannels agent={agent} /> : <LocalChannels agent={agent} />;
}

const GRID = 'grid grid-cols-1 gap-2 sm:grid-cols-2 lg:grid-cols-3';
const CARD = 'flex items-center gap-2 rounded-md border px-3 py-2';

/** On the hub: what is linked to the agent. A channel is connected on the computer that holds the agent. */
function WiredChannels({ agent }: { agent: Agent }) {
  const wired = useAgentChannels(agent);
  if (!wired) return <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />;
  if (wired === UNREAD_CHANNELS)
    return (
      <p className="text-sm text-destructive" role="alert" data-testid="agent-channels-unread">
        <Trans>Could not read its channels. Reload the page to try again.</Trans>
      </p>
    );
  const live = wired.webhooks.filter((hook) => hook.status === 'active').map((hook) => hook.provider);
  const providers = [...new Set(live)];
  if (providers.length === 0)
    return (
      <p className="text-sm text-muted-foreground" data-testid="agent-channels-empty">
        <Trans>No channels yet. Connect one in the Flowpad app, on the computer this agent is built on.</Trans>
      </p>
    );
  return (
    <div className={GRID} data-testid="agent-channels">
      {providers.map((provider) => (
        <div key={provider} className={CARD} data-testid="agent-channel" data-channel={provider} data-connected>
          <FlowIcon icon={`brands.${provider}`} className="size-[17px] shrink-0" />
          <span className="min-w-0 flex-1 truncate text-sm">{PROVIDER_TITLE[provider] ?? provider}</span>
          <span className="px-1 text-xs text-green-500">
            <Trans>Connected</Trans>
          </span>
        </div>
      ))}
    </div>
  );
}

function LocalChannels({ agent }: { agent: Agent }) {
  const { t } = useLingui();
  const owner = useMemo(() => new TypeId(agent.typeId.type, agent.id), [agent.typeId.type, agent.id]);
  const { rows, choices, specFor, builtInOffered, loading } = useAttachedChannels(owner);
  const { specs } = useSourceSpecs();
  const [connecting, setConnecting] = useState<SourceChoice | null>(null);
  const { deleting, setDeleting, remove, confirm } = useSourceDelete();

  // Flowpad's own bot is one of a channel's ways, whether or not its driver is grouped with the others here.
  const isOn = (choice: SourceChoice) => (source: DataSource) => {
    const spec = specFor(source.provider);
    if (choice.offer)
      return offerOf(spec, (source.config ?? {}) as Record<string, string | undefined>) === choice.offer;
    return source.provider === choice.spec.name || (!!spec?.group && spec.group === choice.label);
  };
  /** The chat channels Flowpad has a bot on connect through it first; every other one opens its own form. */
  const wizardOf = (choice: SourceChoice) => {
    const channel = choice.label.toLowerCase() as OnboardingChannel;
    if (!(channel in OPTIONS)) return null;
    const ways = specs.filter((s) => s.group === choice.label);
    const bot = ways.find((s) => s.setup_wizards.some((stage) => stage.stage === 'connect'));
    const own = ways.find((s) => s !== bot) ?? (choice.spec !== bot ? choice.spec : null);
    return bot && own ? { channel, bot, own: { ...choice, spec: own, picked: true } } : null;
  };

  if (loading) return null;
  const wizard = connecting && wizardOf(connecting);
  return (
    <div className={GRID} data-testid="agent-channels">
      {choices.map((choice) => {
        const Glyph = lucideByName(choice.iconName);
        const sources = rows.filter(isOn(choice));
        const live = sources.some((s) => !s.needsSetup);
        const off = !!choice.spec.provisioned && !builtInOffered;
        // The agent's own mailbox is "Email" to a person; Gmail and Outlook are named after their product.
        const label = choice.spec.provisioned ? t`Email` : choice.label;
        return (
          <div
            key={choice.key}
            className={CARD}
            data-testid="agent-channel"
            data-channel={choice.key}
            data-connected={live}
          >
            <IconWithBadge
              Base={Glyph}
              Badge={choice.badgeName ? lucideByName(choice.badgeName) : null}
              className="size-[17px] shrink-0"
            />
            <span className="min-w-0 flex-1 truncate text-sm">{label}</span>
            {live ? (
              <Popover>
                <PopoverTrigger asChild>
                  <button
                    type="button"
                    className="px-1 text-xs text-green-500 underline-offset-2 hover:underline"
                    aria-label={t`${label} is connected: pause, set up or remove it`}
                    data-testid="agent-channel-connected"
                  >
                    <Trans>Connected</Trans>
                  </button>
                </PopoverTrigger>
                <PopoverContent align="end" className="w-72 p-0" onFocusOutside={(e) => e.preventDefault()}>
                  <ChannelList title={label} sources={sources} specFor={specFor} onDelete={setDeleting} />
                </PopoverContent>
              </Popover>
            ) : (
              <Button
                size="sm"
                variant="outline"
                disabled={off}
                title={off ? t`${label} is off on this hub` : undefined}
                onClick={() => (sources[0] ? openSourceSetup(sources[0]) : setConnecting(choice))}
                aria-label={sources[0] ? t`Finish connecting ${label}` : t`Connect ${label}`}
                data-testid="agent-channel-connect"
              >
                {sources[0] ? <Trans>Finish setup</Trans> : <Trans>Connect</Trans>}
              </Button>
            )}
          </div>
        );
      })}
      {wizard && <AgentConnectDialog agent={agent} {...wizard} onClose={() => setConnecting(null)} />}
      {connecting && !wizard && (
        <DataSourceDialog
          open
          onOpenChange={(open) => !open && setConnecting(null)}
          owner={owner}
          initial={connecting}
          variant="channel"
        />
      )}
      <ConfirmDialog
        open={!!deleting}
        onOpenChange={(open) => !open && setDeleting(null)}
        variant="destructive"
        {...confirm}
        onConfirm={() => deleting && void remove(deleting)}
      />
    </div>
  );
}
