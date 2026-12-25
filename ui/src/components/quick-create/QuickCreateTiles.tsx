import { cn } from '@src/lib/utils';
import { Loader2 } from 'lucide-react';
import {
  forwardRef,
  type ButtonHTMLAttributes,
  type ComponentType,
  type ReactNode,
} from 'react';

/** How long a tile waits before explaining itself. Exported so every surface
 *  built from `DesktopTile` opens its tip on the same beat — two surfaces with
 *  two delays read as one of them lagging. */
export const TILE_TIP_DELAY = 500;

/** Icon components accept a className — both lucide icons and the brand SVGs. */
type TileIcon = ComponentType<{ className?: string }>;

export type DesktopTileProps = {
  /** The type/action glyph. Optional only because `iconSlot` can stand in for
   *  it; pass exactly one. */
  Icon?: TileIcon;
  label: string;
  /** A ready-made face to draw INSTEAD of `Icon` — for a tile whose glyph is
   *  bound to one entity rather than to a type (an agent's avatar). An inline
   *  `Icon={(p) => <Avatar …/>}` adapter would have a new component identity on
   *  every render and remount its `<img>` each time; a node does not. `loading`
   *  still wins over both. */
  iconSlot?: ReactNode;
  iconClassName?: string;
  disabled?: boolean;
  /** In-flight: show a spinner instead of `Icon` and refuse clicks. Lives here
   *  rather than in each caller so every tile spells "working" the same way. */
  loading?: boolean;
} & Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'disabled'>;

/**
 * The square icon-over-label tile every "New …" affordance on project home
 * uses — sized to match the favorites desktop grid. Exported so
 * sibling surfaces (hub home's projects and desktops) present the same shape
 * rather than inventing a second look for the same kind of act.
 */
export const DesktopTile = forwardRef<HTMLButtonElement, DesktopTileProps>(function DesktopTile(
  { Icon, iconSlot, label, iconClassName, disabled, loading, className, onClick, ...rest },
  ref,
) {
  const inert = disabled || loading;
  return (
    <button
      ref={ref}
      type="button"
      onClick={inert ? undefined : onClick}
      aria-disabled={inert || undefined}
      aria-busy={loading || undefined}
      aria-label={label}
      className={cn(
        'flex h-20 w-20 flex-col items-center justify-center gap-1.5 rounded-md border border-border bg-background text-muted-foreground transition-colors focus:outline-none focus-visible:ring-2 focus-visible:ring-ring',
        inert
          ? 'cursor-not-allowed opacity-50'
          : 'cursor-pointer hover:border-primary hover:bg-accent hover:text-foreground',
        className,
      )}
      {...rest}
    >
      {loading ? (
        <Loader2 className={cn('h-7 w-7 animate-spin', iconClassName)} />
      ) : (
        (iconSlot ?? (Icon ? <Icon className={cn('h-7 w-7', iconClassName)} /> : null))
      )}
      <span className="line-clamp-2 w-full text-balance break-words px-1 text-center text-[10px] font-medium leading-tight">
        {label}
      </span>
    </button>
  );
});

/** One labelled group of tiles. `headerExtra` sits beside the heading, for a
 *  control that scopes the whole group (the folder sources' private/shared). */
export function TileSection({
  title,
  headerExtra,
  children,
}: {
  title: ReactNode;
  headerExtra?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section>
      <div className="mb-2 flex items-center gap-3">
        <h3 className="text-sm font-semibold text-foreground">{title}</h3>
        {headerExtra}
      </div>
      <div className="flex flex-wrap gap-3">{children}</div>
    </section>
  );
}
