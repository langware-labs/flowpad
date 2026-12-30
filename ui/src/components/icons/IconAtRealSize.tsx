/** One icon as the places that will show it draw it: at their real size, on dark and on light. */
import { useMemo, type ReactNode } from 'react';
import { useLingui } from '@lingui/react/macro';
import { Agent, DataSource, Project, type AnyEntity, type IconDraft, type TypeId } from '@sdk';
import { AgentAvatar } from '@src/components/agents/AgentAvatar';
import { colorForIdentityKey } from '@src/components/conversation/avatar-color';
import { sourceGlyphs } from '@src/components/data-sources/source-icon';
import { useSourceGlyphs } from '@src/components/data-sources/SourceGlyph';
import { useSourceSpecs } from '@src/components/data-sources/use-source-specs';
import { IconWithBadge, type IconComp } from '@src/components/graph-view/icons/IconWithBadge';
import { useThingIcon } from '@src/components/graph-view/ui/ShownEntityIcon';
import { noteSwatchHex } from '@src/components/notes/note-palette';
import { tabMarkIcon, useNotesAndMarks } from '@src/hooks/use-entity-notes';
import { useEntity } from '@src/hooks/entity-hooks';
import { useOwnIcon } from '@src/hooks/use-shown-types';
import { lucideByName } from '@src/lib/lucide-by-name';
import { cn } from '@src/lib/utils';
import { svgUri } from './icon-files';

/** A choice, drawn as every icon is: in the text's colour, or as a picture when it has colours of its own. The drawing
 *  is only ever an image, never part of the page. */
export function DraftIcon({ draft, className, color }: { draft: IconDraft; className?: string; color?: string }) {
  if (!draft.svg) {
    const Icon = lucideByName(draft.icon);
    return <Icon className={className} color={color} aria-hidden />;
  }
  const url = `url("${svgUri(draft.svg)}")`;
  return draft.tintable ? (
    <span className={cn('fp-icon fp-icon-mask', className)} style={{ WebkitMaskImage: url, maskImage: url, color }} aria-hidden />
  ) : (
    <img src={svgUri(draft.svg)} alt="" className={className} />
  );
}

/** Tailwind sizes of the places below; each is the class the real component uses. */
const SIZE = { 12: 'size-3', 14: 'size-3.5', 16: 'size-4', 20: 'size-5', 28: 'size-7' } as const;
type Px = keyof typeof SIZE;

interface Place {
  label: string;
  px: Px;
  draw: (px: Px) => ReactNode;
}

export function IconAtRealSize({
  target,
  tab,
  name,
  draft,
}: {
  target: TypeId | null;
  tab: boolean;
  name: string;
  /** The choice to show; without one, the icon it has now. */
  draft: IconDraft | undefined;
}) {
  const { t } = useLingui();
  const { data: entity } = useEntity<AnyEntity>(target);
  const { marks } = useNotesAndMarks(tab);
  const thingIcon = useThingIcon();
  const { specFor } = useSourceSpecs({ enabled: target?.type === DataSource.type });
  const glyphsOf = useSourceGlyphs();
  // The colour stays when the icon changes.
  const color = noteSwatchHex(useOwnIcon()({ id: tab ? null : target?.id })?.color);
  const mark = tab ? tabMarkIcon(marks.find((note) => note.target_id === target?.id)) : null;

  const Glyph = useMemo<IconComp | null>(() => {
    if (draft) return ({ className }) => <DraftIcon draft={draft} className={className} color={color} />;
    if (mark) return lucideByName(mark.icon);
    return target ? thingIcon(target.type, { id: target.id }) : null;
    // eslint-disable-next-line react-hooks/exhaustive-deps -- a draft never changes; the object is new on every update
  }, [draft?.svg, draft?.icon, mark?.icon, target?.type, target?.id, thingIcon, color]);

  const bare = (px: Px) => (Glyph ? <Glyph className={cn('shrink-0', SIZE[px])} /> : null);
  const named = (px: Px) => (
    <span className="flex min-w-0 max-w-full items-center gap-2 px-2 text-sm font-medium">
      {bare(px)}
      <span className="truncate">{name}</span>
    </span>
  );
  const face = (circle: string) => (px: Px) => {
    if (!(entity instanceof Agent)) return null;
    if (!draft) return <AgentAvatar agent={entity} className={cn(circle, 'text-xs')} glyphClassName={SIZE[px]} />;
    return (
      <span
        className={cn('grid place-items-center rounded-full text-white', circle, !entity.color && colorForIdentityKey(entity.name || entity.id))}
        style={entity.color ? { backgroundColor: entity.color } : undefined}
      >
        {bare(px)}
      </span>
    );
  };
  const badged = (px: Px) => {
    if (!(entity instanceof DataSource)) return null;
    const spec = specFor(entity.provider ?? '');
    // Its brand is the badge from the moment it has an icon of its own.
    const { Base, Badge } = draft
      ? { Base: Glyph!, Badge: sourceGlyphs(spec, entity.channel).Base }
      : glyphsOf(spec, entity.channel, entity.id);
    return <IconWithBadge Base={Base} Badge={Badge} className={cn('shrink-0', SIZE[px])} />;
  };

  const isProject = target?.type === Project.type;
  const places: Place[] = tab
    ? [
        { label: t`Tab`, px: 14, draw: named },
        { label: t`Tab's card`, px: 16, draw: named },
      ]
    : target?.type === Agent.type
      ? [
          { label: t`Chat`, px: 12, draw: face('size-5') },
          { label: t`Home`, px: 20, draw: face('size-9') },
          { label: t`Its page`, px: 28, draw: face('size-14') },
        ]
      : target?.type === DataSource.type
        ? [
            { label: t`Message`, px: 12, draw: badged },
            { label: t`Channel list`, px: 20, draw: badged },
            { label: t`Its page`, px: 28, draw: badged },
          ]
        : target
          ? [
              { label: isProject ? t`Beside its name` : t`Tab`, px: 14, draw: named },
              { label: t`Address bar`, px: 16, draw: named },
              { label: isProject ? t`Its page` : t`Assets list`, px: 16, draw: named },
            ]
          : [
              { label: t`Tab`, px: 14, draw: bare },
              { label: t`List`, px: 16, draw: bare },
              { label: t`Agent page`, px: 28, draw: bare },
            ];

  const ground = tab ? 'h-[54px]' : 'min-h-11 py-1.5';
  return (
    <div className="grid grid-cols-[auto_1fr_1fr] items-center gap-y-1.5" data-testid="icon-real-size">
      {places.map(({ label, px, draw }) => (
        <div key={label} className="contents">
          <p className="whitespace-nowrap pe-3.5 font-medium">
            {label}
            <span dir="ltr" className="block text-xs font-normal tabular-nums text-muted-foreground rtl:text-end">{px} px</span>
          </p>
          <div className={cn('grid min-w-0 place-items-center rounded-s-lg border border-e-0 border-border bg-background text-foreground [--background:0_0%_3.9%] [--foreground:0_0%_98%]', ground)}>
            {draw(px)}
          </div>
          <div className={cn('grid min-w-0 place-items-center rounded-e-lg border border-s-0 border-border bg-background text-foreground [--background:0_0%_100%] [--foreground:0_0%_3.9%]', ground)}>
            {draw(px)}
          </div>
        </div>
      ))}
    </div>
  );
}
