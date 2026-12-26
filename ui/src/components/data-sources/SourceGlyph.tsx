import { useCallback } from 'react';
import { useIconPacks } from '@sdk/react/hooks/useIconPacks';
import { IconWithBadge } from '@src/components/graph-view/icons/IconWithBadge';
import { useOwnIcon } from '@src/hooks/use-shown-types';
import { sourceGlyphs, type SpecGlyphs } from './source-icon';

/** `sourceGlyphs` of one configured source: the icon somebody gave it, badged with its brand, else its brand. */
export function useSourceGlyphs(): (
  spec: SpecGlyphs | null | undefined,
  channel: string | null | undefined,
  sourceId: string | null | undefined,
) => ReturnType<typeof sourceGlyphs> {
  const ownIcon = useOwnIcon();
  const packs = useIconPacks();
  return useCallback(
    (spec, channel, sourceId) => sourceGlyphs(spec, channel, ownIcon({ id: sourceId })?.icon),
    // An own icon can be drawn from the moment its pack is here.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [ownIcon, packs],
  );
}

/** One source's mark, for a row that is built outside a hook. */
export function SourceGlyph({
  source,
  spec,
  className,
}: {
  source: { id: string; channel?: string | null };
  spec: SpecGlyphs | null | undefined;
  className?: string;
}) {
  return <IconWithBadge {...useSourceGlyphs()(spec, source.channel, source.id)} className={className} />;
}
