import { useMemo } from 'react';
import type { DataDriver, DataSource } from '@sdk';
import { useChannelAttribution, type ChannelAttribution } from '@src/components/conversation/channel-attribution';
import type { ContactChannel } from '@src/components/contact-picker/use-contacts';
import { useOwnedSources } from '@src/components/data-sources/use-owned-sources';
import { isListedChannel } from '@src/components/data-sources/use-source-specs';

/** One of the user's own channel accounts a new conversation can go out on. */
export interface StartChannel extends ContactChannel {
  attribution: ChannelAttribution;
  source: DataSource;
}

const canStart = (source: DataSource, spec: DataDriver | undefined): boolean =>
  isListedChannel(source, spec) && !!spec?.starts_with;

/** The user's channel accounts that can write to somebody first, by name. A channel with several accounts is
 *  named by the account: the person says which one the message goes out from. */
export function useStartChannels(enabled: boolean): StartChannel[] {
  const { sources, specFor } = useOwnedSources(undefined, canStart, { enabled });
  const { attributionForConversation } = useChannelAttribution();
  return useMemo(
    () =>
      sources
        .map((source) => {
          // Never null: a listed channel has a name, and no conversation's own spec is asked about.
          const attribution = attributionForConversation({
            channel: source.channel,
            channel_source_id: source.id,
            channel_spec: null,
          })!;
          const several = sources.filter((s) => s.channel === source.channel).length > 1;
          return {
            channel: source.channel,
            byEmail: specFor(source.provider)?.starts_with === 'email',
            label: several && source.name ? source.name : attribution.label,
            attribution,
            source,
          };
        })
        .sort((a, b) => a.label.localeCompare(b.label)),
    [sources, specFor, attributionForConversation],
  );
}
