import { useCallback } from 'react';
import { useLingui } from '@lingui/react/macro';
import { MessageSquare } from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { DataSource, type Conversation } from '@sdk';
import type { IChannelSpec, ICloudOrigin, ICloudOriginLocal } from '@sdk';
import { Badge } from '@src/components/ui/badge';
import { sourceIconName } from '@src/components/data-sources/source-icon';
import { useSourceGlyphs } from '@src/components/data-sources/SourceGlyph';
import { IconWithBadge } from '@src/components/graph-view/icons/IconWithBadge';
import { sourcesQuery, useSourceSpecs } from '@src/components/data-sources/use-source-specs';
import { useEntitiesQuery } from '@src/hooks/entity-hooks';
import { cn } from '@src/lib/utils';
import { COMPACT } from './CategoryChips';
import { deskChipLabel } from './conversation-category';
import { humanizeType } from '@src/utils/humanize';
import { APP_ACCESS_CHANNEL, AUTOMATIONS_CHANNEL, DIAGNOSIS_CHANNEL } from '@src/components/stream-inbox-view/channel-owner';

/**
 * ONE resolver from a message's channel to its glyph + label, and the compact
 * chip that renders it. The icon comes from the DATA SOURCE SPECS — the same
 * assets the Data Sources screen renders — never from a per-vendor map:
 *
 *   1. `origin_local.data_source_id` → that source's spec (exact — the very
 *      source this message arrived through), else the source whose `channel`
 *      matches `origin.kind`.
 *   2. The spec's `channel_icon_names[kind]` (a multi-channel transport like
 *      `agent` names each channel's glyph), else its `icon_name`.
 *   3. A spec named exactly like the channel (the API `slack` spec), same two
 *      fields.
 *   4. One generic fallback for a channel nothing installed can name.
 *
 * Labels never come from a map either: `humanizeType` renders `gmail` →
 * "Gmail", `google_chat` → "Google Chat", exactly as everywhere else.
 */

// Same global cached queries the Data Sources screen runs — no new fetches.

export interface ChannelAttribution {
  icon: LucideIcon;
  /** Whose way it is, on the channel's mark (Flow on WhatsApp) — the same pair the source's own row shows. */
  badge: LucideIcon | null;
  label: string;
  /** The data source that carries this channel, when one is set up here. */
  sourceId?: string;
}

export function channelLabel(kind: string | undefined | null): string {
  const key = (kind || '').trim().toLowerCase();
  return key ? humanizeType(key) : '';
}

const NO_SOURCES: DataSource[] = [];

/**
 * THE resolution rule from a message's origin to its DataSource — the exact
 * pointer (`origin_local.data_source_id`) first, else the source whose
 * `channel` matches `origin.kind`. One copy, shared by the attribution chip
 * and the attention-polling hook: two hand-rolled versions of "which source
 * does this conversation belong to" would drift, and the badge could
 * attribute one source while attention polls a different one.
 */
export function sourceForOrigin(
  sources: DataSource[],
  origin: ICloudOrigin | null | undefined,
  originLocal?: ICloudOriginLocal | null,
): DataSource | undefined {
  if (!origin?.kind) return undefined;
  const kind = origin.kind.trim().toLowerCase();
  return (
    (originLocal?.data_source_id ? sources.find((s) => s.id === originLocal.data_source_id) : undefined) ??
    sources.find((s) => (s.channel || '').trim().toLowerCase() === kind)
  );
}

export function useChannelAttribution() {
  const { t } = useLingui();
  const { specFor } = useSourceSpecs();
  const { data: sources = NO_SOURCES } = useEntitiesQuery<DataSource>(sourcesQuery);
  const glyphsOf = useSourceGlyphs();

  const attributionFor = useCallback(
    (
      origin: ICloudOrigin | null | undefined,
      originLocal?: ICloudOriginLocal | null,
      channelSpec?: IChannelSpec | null,
    ): ChannelAttribution | null => {
      // The conversation's channel says whether its rows wear a chip — Flowpad's own chat
      // declares none. A hub runtime has no spec and keeps the origin rule.
      if (channelSpec && !channelSpec.chip) return null;
      if (!origin?.kind) return null;
      const kind = origin.kind.trim().toLowerCase();
      const source = sourceForOrigin(sources, origin, originLocal);
      // Source first, like the icon: the driver that delivered the row names it
      // ("Agent Email" — cloud_email stamps the generic `email` kind, which no
      // spec names). Then the kind's own spec ("Help desk", not "Helpdesk");
      // `humanizeType` only for a channel nothing names.
      const sourceSpec = source ? specFor(source.provider) : undefined;
      const kindSpec = specFor(kind);
      // A multi-channel transport (`agent`) names each channel's glyph, and its
      // rows are labelled by that channel too — a Slack row reads "Slack", not
      // "Agent transport".
      const byChannel = !!sourceSpec?.channel_icon_names?.[kind];
      // A driver in a group is one way to that CHANNEL ("Flow — no setup" is a way to WhatsApp): the row names the
      // channel, the group, never the way's own title.
      // A help desk source is named after its desk: staff see WHICH desk ("GTM Studio help desk").
      const deskName = source?.provider === 'helpdesk' ? (source.name || '').trim() : '';
      const label =
        (deskName ? deskChipLabel(deskName) : undefined) ||
        (byChannel ? undefined : sourceSpec?.group || sourceSpec?.title) ||
        kindSpec?.group ||
        kindSpec?.title ||
        // Flowpad's own Diagnosis channel is named in the person's language, like its 🩺 mark.
        (kind === DIAGNOSIS_CHANNEL ? t`Diagnosis` : undefined) ||
        (kind === AUTOMATIONS_CHANNEL ? t`Automations` : undefined) ||
        (kind === APP_ACCESS_CHANNEL ? t`App access` : undefined) ||
        // A channel no source delivers (the hub's Chat API thread) is named by the conversation's own spec.
        (channelSpec?.name === kind ? channelSpec.title : undefined) ||
        channelLabel(kind);
      // The first spec that names a glyph; none: a chat bubble, not the DataSource type's registry glyph.
      const ownSpec = channelSpec?.name === kind ? { icon_name: channelSpec.icon_name } : undefined;
      const spec = [sourceSpec, kindSpec, ownSpec].find((x) => sourceIconName(x, kind));
      if (!spec) return { icon: MessageSquare, badge: null, label, sourceId: source?.id };
      const { Base, Badge } = glyphsOf(spec, kind, source?.id);
      return { icon: Base, badge: Badge, label, sourceId: source?.id };
    },
    [sources, specFor, glyphsOf, t],
  );

  /** A channel by its name alone: a profile's, a room's. */
  const attributionForChannel = useCallback(
    (channel: string) => attributionFor({ kind: channel, namespace: '', key: '', url: null }),
    [attributionFor],
  );

  /** A whole conversation's channel — what its header names it by, before any message is read. */
  const attributionForConversation = useCallback(
    (conv: Pick<Conversation, 'channel' | 'channel_source_id' | 'channel_spec'>) =>
      conv.channel
        ? attributionFor(
            { kind: conv.channel, namespace: '', key: '', url: null },
            conv.channel_source_id ? { data_source_id: conv.channel_source_id, source_item_id: '' } : null,
            conv.channel_spec,
          )
        : null,
    [attributionFor],
  );

  return { attributionFor, attributionForChannel, attributionForConversation };
}

// Same compact treatment as CategoryChips — one visual language, no new pill.
// The source chip is the one a row is recognised BY, so its glyph is bigger than
// a category's and keeps its brand colour; a soft violet tint makes it catch the eye.
const SOURCE_CHIP = cn(
  COMPACT,
  'gap-1 border-violet-500/40 bg-violet-500/10 ps-1 pe-1.5 py-px text-[10px] font-semibold text-violet-700 dark:text-violet-300',
);

/** The per-row source chip: icon + channel, for channels whose spec wears one.
 *  Presentational: the LIST resolves attribution once (`useChannelAttribution`)
 *  and hands each row its answer, so 300 rows do not hold 600 query watchers.
 *  Flowpad's own chat declares `chip: false` and renders nothing.
 *
 *  `iconOnly` drops the label for surfaces too narrow to spend a word on it
 *  (the home brief strip) — same resolver, same glyph, label on hover. */
export function SourceChip({
  attribution,
  className,
  iconOnly,
  expandOnHover,
  room,
}: {
  attribution: ChannelAttribution | null;
  className?: string;
  iconOnly?: boolean;
  /** The room the conversation is held in: the chip reads logo + room name, always. */
  room?: string | null;
  /** Icon alone until the host row (a `group`) is hovered, then icon + channel. */
  expandOnHover?: boolean;
}) {
  if (!attribution) return null;
  const { icon, badge } = attribution;
  if (iconOnly) {
    // The tooltip lives on a WRAPPER, never as a child of the glyph: an icon
    // resolved from a spec asset can render an <img>, and a void element may
    // not take children (a nested <title> crashed the home strip).
    return (
      <span
        className={cn('inline-flex shrink-0 items-center', className)}
        data-chip-type="source"
        title={attribution.label}
        aria-label={attribution.label}
      >
        <IconWithBadge Base={icon} Badge={badge} className="size-3.5 shrink-0 text-muted-foreground" />
      </span>
    );
  }
  if (room) {
    return (
      <Badge
        variant="outline"
        className={cn(SOURCE_CHIP, className)}
        data-chip-type="source"
        data-room={room}
        title={attribution.label}
        aria-label={`${attribution.label} · ${room}`}
      >
        <IconWithBadge Base={icon} Badge={badge} className="size-4 shrink-0" />
        {room}
      </Badge>
    );
  }
  return (
    <Badge
      variant="outline"
      className={cn(SOURCE_CHIP, expandOnHover && 'pe-1 group-hover:pe-1.5', className)}
      data-chip-type="source"
      title={attribution.label}
      aria-label={attribution.label}
    >
      <IconWithBadge Base={icon} Badge={badge} className="size-4 shrink-0" />
      {expandOnHover ? <span className="hidden group-hover:inline">{attribution.label}</span> : attribution.label}
    </Badge>
  );
}
