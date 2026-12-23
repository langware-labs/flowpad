import { useLingui } from '@lingui/react/macro';
import { i18n } from '@lingui/core';
import flowpadIcon from '@src/assets/flowpad-icon.png';
import { IconWithBadge } from '@src/components/graph-view/icons/IconWithBadge';
import { sourceLook } from '@src/components/data-sources/source-parts';
import { FLOWPAD_CHANNEL } from '@src/components/stream-inbox-view/channel-owner';
import { Select, SelectContent, SelectItem, SelectTrigger } from '@src/components/ui/select';
import type { StartChannel } from './start-channels';

/** A row's key: the account's source, or Flowpad's own channel. */
const keyOf = (c: StartChannel | null) => c?.source.id ?? FLOWPAD_CHANNEL;

function ChannelGlyph({ on }: { on: StartChannel | null }) {
  if (!on) return <img src={flowpadIcon} alt="" className="size-4 rounded-sm" />;
  return <IconWithBadge Base={on.attribution.icon} Badge={on.attribution.badge} className="size-4 shrink-0" />;
}

/** The channel a new conversation goes out on, as its icon: Flowpad, or one of the user's own accounts. One that
 *  cannot send now is listed with why, and cannot be picked. A Select, not a DropdownMenu: this sits in a dialog,
 *  and a dropdown menu carries its own copy of Radix's focus trap, which then fights the dialog's for the focus. */
export function ChannelButton({
  value,
  channels,
  onChange,
  disabled,
}: {
  value: StartChannel | null;
  channels: StartChannel[];
  onChange: (next: StartChannel | null) => void;
  disabled?: boolean;
}) {
  const { t } = useLingui();
  const name = value?.label ?? 'Flowpad';
  return (
    <Select
      value={keyOf(value)}
      onValueChange={(key) => onChange(channels.find((c) => keyOf(c) === key) ?? null)}
      disabled={disabled}
    >
      <SelectTrigger
        className="h-9 w-auto shrink-0 gap-1 px-2"
        aria-label={t`Channel: ${name}`}
        title={t`Channel: ${name}`}
        data-testid="conversation-channel"
      >
        <ChannelGlyph on={value} />
      </SelectTrigger>
      <SelectContent align="end">
        {[null, ...channels].map((c) => (
          <SelectItem
            key={keyOf(c)}
            value={keyOf(c)}
            disabled={!!c && !c.source.usable}
            data-testid={`conversation-channel-${keyOf(c)}`}
          >
            <span className="flex items-center gap-2">
              <ChannelGlyph on={c} />
              <span className="truncate">{c?.label ?? 'Flowpad'}</span>
              {c && !c.source.usable && (
                <span className="text-xs text-muted-foreground">{i18n._(sourceLook(c.source).label)}</span>
              )}
            </span>
          </SelectItem>
        ))}
      </SelectContent>
    </Select>
  );
}
