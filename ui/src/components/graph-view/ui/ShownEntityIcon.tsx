import { useCallback, type ReactNode } from 'react';
import type { LucideIcon, LucideProps } from 'lucide-react';
import { useIconPacks } from '@sdk/react/hooks/useIconPacks';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { noteSwatchHex } from '@src/components/notes/note-palette';
import { useOwnIcon, useShownType } from '@src/hooks/use-shown-types';
import { isCustomIconName, lucideByName } from '@src/lib/lucide-by-name';
import { EntityIcon, type EntityIconProps } from './EntityIcon';

interface At {
  id?: string | null;
  path?: string | null;
}

const colored = new Map<string, LucideIcon>();

/** An icon that is always drawn in its own colour, whatever the text around it. One component per icon and colour:
 *  a new one on every render would mount it again. */
function iconInColor(icon: string, color: string): LucideIcon {
  const tone = noteSwatchHex(color);
  if (!tone) return lucideByName(icon);
  const key = `${color} ${icon}`;
  let Colored = colored.get(key);
  if (!Colored) {
    const Icon = lucideByName(icon);
    Colored = ((props: LucideProps) => <Icon {...props} color={tone} />) as unknown as LucideIcon;
    colored.set(key, Colored);
  }
  return Colored;
}

/** Reads the icon to draw for a row or a file: its own, in its colour, when it has one that can be drawn here, else the
 *  icon of the type it is shown as. */
export function useThingIcon(): (type: string, at: At) => LucideIcon {
  const shownType = useShownType();
  const ownIcon = useOwnIcon();
  const packs = useIconPacks();
  return useCallback(
    (type, at) => {
      const own = ownIcon({ type, ...at });
      return own && isCustomIconName(own.icon) ? iconInColor(own.icon, own.color) : iconForType(shownType(type, at));
    },
    // An own icon can be drawn from the moment its pack is here.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [shownType, ownIcon, packs],
  );
}

/**
 * `EntityIcon` of one thing: its own icon, else the one of the type it is SHOWN as (a document with statements draws
 * the Statements icon). A component, because tab chips and tree rows are built outside a hook and kept: the answer is
 * read when drawn.
 */
export function ShownEntityIcon({ id, path, ...props }: Omit<EntityIconProps, 'id' | 'path' | 'Icon'> & At) {
  return <EntityIcon {...props} Icon={useThingIcon()(props.type, { id, path })} />;
}

/** The icon the file at `path` has of its own (a nano-app's); `children` when it has none. */
export function FileOwnIcon({ path, className, children }: { path: string; className?: string; children: ReactNode }) {
  const own = useOwnIcon()({ path });
  return own ? <ShownEntityIcon type={own.type} id={own.id} showLocationTooltip={false} className={className} /> : children;
}
