/** The ways a chat channel connects, and the code that links it: drawn the same by the first-agent card and by an
 *  agent's own Channels. */
import type { OnboardingChannel, OnboardingMethod } from '@sdk';
import { FlowIcon } from '@sdk/react/FlowIcon';
import { Trans } from '@lingui/react/macro';
import { Loader2, Mail } from 'lucide-react';

import flowpadIcon from '@src/assets/flowpad-icon.png';
import { PROVIDER_TITLE } from '@src/components/inbound/inbound-model';
import { CopyButton } from '@src/components/ui/copy-button';
import { cn } from '@src/lib/utils';

/** One way to connect a channel: Flowpad's own bot/number/app, or the person's own. */
export type ConnectOption = {
  id: string;
  method: OnboardingMethod;
  title: string;
  hint: string;
  disabled?: boolean;
  /** The driver's setting that makes this way what it is: its form opens on it. */
  field?: string;
};

/** In picker order: email first. */
export const OPTIONS: Record<OnboardingChannel, ConnectOption[]> = {
  email: [
    {
      id: 'agent_email',
      method: 'flowpad',
      title: 'Agent email address',
      hint: 'Flowpad gives it its own address. It answers from there.',
    },
    { id: 'own_gmail', method: 'own', title: 'Your Gmail', hint: '', disabled: true },
  ],
  slack: [
    {
      id: 'flowpad_app',
      method: 'flowpad',
      title: 'Flow Slack bot',
      hint: 'Add the Flowpad bot to Slack. It replies as the bot.',
    },
    { id: 'own_bot', method: 'own', title: 'Your own bot', hint: 'A Slack app you create. It replies as your bot.' },
    {
      id: 'own_app',
      method: 'own',
      title: 'Me agent',
      hint: 'It replies as you, with your Slack login, in one channel.',
    },
  ],
  whatsapp: [
    { id: 'flowpad_bot', method: 'flowpad', title: 'Flow WhatsApp bot', hint: 'Message our number from your phone.' },
    { id: 'meta_api', method: 'own', title: 'Meta API', hint: 'Your own WhatsApp Business number on Meta Cloud API.' },
    { id: 'custom_api', method: 'own', title: 'Custom API', hint: 'Any Meta-compatible API.', field: 'base_url' },
  ],
  telegram: [
    { id: 'flowpad_bot', method: 'flowpad', title: 'Flow bot', hint: 'Open our bot and press Start.' },
    { id: 'own_bot', method: 'own', title: 'Your own bot', hint: 'Paste the token BotFather gave you.' },
  ],
};

/** The channels' names: the Channels screen's provider titles, plus email (no provider). */
export const CHANNEL_TITLE: Record<OnboardingChannel, string> = { email: 'Email', ...PROVIDER_TITLE } as Record<
  OnboardingChannel,
  string
>;
const SUPPORT_EMAIL = 'support@langware.ai';

/** A channel's mark: its brand icon, or a mail glyph for email (no brand). */
export function ChannelIcon({ channel, className }: { channel: OnboardingChannel; className: string }) {
  if (channel === 'email') return <Mail aria-hidden className={cn(className, 'text-primary')} />;
  return <FlowIcon icon={`brands.${channel}`} className={className} />;
}

/** One card per way to connect the channel; the picked one is lit. */
export function ConnectOptions({
  channel,
  selected,
  onSelect,
}: {
  channel: OnboardingChannel;
  /** The picked option's id. */
  selected: string | null;
  onSelect: (option: ConnectOption) => void;
}) {
  return (
    <div className="flex gap-3">
      {OPTIONS[channel].map((o) => (
        <button
          key={o.id}
          type="button"
          data-testid={`first-agent-option-${o.id}`}
          disabled={o.disabled}
          aria-disabled={o.disabled}
          onClick={() => onSelect(o)}
          className={cn(
            'flex flex-1 flex-col gap-1 rounded-lg border p-3 text-left',
            o.disabled
              ? 'cursor-not-allowed border-border bg-background opacity-60'
              : selected === o.id
                ? 'border-primary/50 bg-primary/10'
                : 'border-border bg-background hover:bg-accent',
          )}
        >
          <span className="flex items-center gap-2">
            {o.method === 'flowpad' ? (
              // Flowpad's own bot: the Flow logo with the channel as a sub icon.
              <span className="relative h-6 w-6 shrink-0">
                <img src={flowpadIcon} alt="" className="h-6 w-6 rounded-sm" />
                <ChannelIcon
                  channel={channel}
                  className="absolute -bottom-1 -right-1 h-3.5 w-3.5 rounded-full bg-card"
                />
              </span>
            ) : o.id === 'own_gmail' ? (
              <FlowIcon icon="brands.gmail" className="h-6 w-6 shrink-0" />
            ) : (
              <ChannelIcon channel={channel} className="h-6 w-6 shrink-0" />
            )}
            <span className={cn('text-sm font-semibold', selected === o.id ? 'text-primary' : 'text-foreground')}>
              {o.title}
            </span>
          </span>
          <span className="text-xs text-muted-foreground">
            {o.disabled ? (
              <Trans>
                Contact{' '}
                <a
                  className="text-primary underline"
                  href={`mailto:${SUPPORT_EMAIL}`}
                  onClick={(e) => e.stopPropagation()}
                >
                  {SUPPORT_EMAIL}
                </a>{' '}
                to enable
              </Trans>
            ) : (
              o.hint
            )}
          </span>
        </button>
      ))}
    </div>
  );
}

/** What the person sends the Flowpad bot, and that it is being waited for. */
export function LinkCode({ code }: { code: string }) {
  return (
    <>
      <p className="flex flex-wrap items-center gap-1 text-muted-foreground">
        <Trans>Then send this to the Flowpad bot:</Trans>{' '}
        <code data-testid="first-agent-code" className="rounded bg-muted px-1">
          link {code}
        </code>{' '}
        <CopyButton value={`link ${code}`} />
      </p>
      <p className="text-xs text-muted-foreground">
        <Loader2 className="mr-1 inline h-3 w-3 animate-spin" />
        <Trans>Waiting for your message…</Trans>
      </p>
    </>
  );
}
