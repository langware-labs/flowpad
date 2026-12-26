/**
 * ONE rule from a source (or a bare channel) to its glyph name. It used to live
 * twice — on the card and in the stream inbox's channel attribution — and the
 * attached-channels bar would have been the third copy.
 *
 *   1. the spec's `channel_icon_names[channel]` — a multi-channel transport
 *      (agent) names each channel's glyph, so a Gmail row and a Slack row
 *      don't both read "robot";
 *   2. else the spec's own `icon_name`;
 *   3. else '' — the caller picks its generic fallback (the DataSource type's
 *      registry glyph on a source row; a chat bubble on a source-less origin).
 *
 * A pure function on purpose: the specs are one global query, and whoever
 * already holds the spec passes it in rather than subscribing again.
 */
import type { LucideIcon } from 'lucide-react';
import { DataSource, type DataDriver } from '@sdk';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { isCustomIconName, lucideByName } from '@src/lib/lucide-by-name';

export type SpecGlyphs = Partial<
  Pick<DataDriver, 'icon_name' | 'channel_icon_names' | 'channel_badge_icon_names' | 'group_icon_name'>
>;

export function sourceIconName(spec: SpecGlyphs | null | undefined, channel: string | null | undefined): string {
  const byChannel = channel ? spec?.channel_icon_names?.[channel] : undefined;
  return byChannel || spec?.icon_name || '';
}

/** The glyph component for a source row: the rule above, else the type's registry icon. */
export function sourceIcon(spec: SpecGlyphs | null | undefined, channel: string | null | undefined): LucideIcon {
  const name = sourceIconName(spec, channel);
  return name ? lucideByName(name) : iconForType(DataSource.type);
}

/**
 * The glyph pair for a source or a driver card: the CHANNEL's mark, badged with whose way it is. A driver in a group
 * whose own icon differs from the group's (Flow's: Flowpad in the WhatsApp / Telegram / Slack group) is the group's
 * glyph with its own as the badge; a channel the driver badges (`channel_badge_icon_names`: reached through a browser)
 * carries that badge; anything else is its plain glyph. One rule for the choice card and the row, so the
 * two cannot drift apart.
 *
 * `own` is the icon somebody gave this one source: it is the glyph, and the channel's mark is its badge ("Work
 * WhatsApp" still reads as WhatsApp). Read it with `useSourceGlyphs`.
 */
export function sourceGlyphs(
  spec: SpecGlyphs | null | undefined,
  channel: string | null | undefined,
  own?: string | null,
): { Base: LucideIcon; Badge: LucideIcon | null } {
  const Glyph = sourceIcon(spec, channel);
  const group = spec?.group_icon_name;
  if (own && isCustomIconName(own)) {
    const brand = group || sourceIconName(spec, channel);
    return { Base: lucideByName(own), Badge: brand ? lucideByName(brand) : null };
  }
  if (group && group !== spec?.icon_name) return { Base: lucideByName(group), Badge: Glyph };
  const badge = channel ? spec?.channel_badge_icon_names?.[channel] : undefined;
  return { Base: Glyph, Badge: badge ? lucideByName(badge) : null };
}
