import { forwardRef, type ButtonHTMLAttributes, type ReactNode } from 'react';
import { useLingui } from '@lingui/react/macro';
import { Pencil, Plus, X } from 'lucide-react';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { cn } from '@src/lib/utils';
import { tagChipStyle } from '../tag-chip';
import { QuickTagMenu, type QuickTagProps } from './QuickTag';
import './quick-tag.css';

type PillProps = {
  name: string;
  color?: string | null;
  /** What its pencil changes; absent, it has none. */
  quick?: Omit<QuickTagProps, 'value'>;
  /** After the pencil: what else the pill says. */
  more?: ReactNode;
} & Omit<ButtonHTMLAttributes<HTMLButtonElement>, 'name' | 'color'>;

/** A tag with the pencil inside it. A click on the tag itself is the caller's (`onClick`, or a trigger around it). */
export const TagPill = forwardRef<HTMLButtonElement, PillProps>(function TagPill(
  { name, color, quick, more, className, onClick, ...button },
  ref,
) {
  const { t } = useLingui();
  const Icon = iconForType('tag');
  const label = (
    <>
      <Icon className="size-3 shrink-0" />
      <span className="truncate">{name.split('.').at(-1)}</span>
    </>
  );
  return (
    <span className={cn('tag-pill', className)} data-size="sm" data-tag={name} style={tagChipStyle(color)}>
      {onClick ? (
        <button ref={ref} type="button" title={name} {...button} onClick={onClick} className="tag-pill-open">
          {label}
        </button>
      ) : (
        <span title={name} className="tag-pill-open !cursor-default">
          {label}
        </span>
      )}
      {quick && (
        <QuickTagMenu
          {...quick}
          value={name}
          trigger={
            <button
              type="button"
              className="tag-pen"
              aria-label={t`Change tag ${name}`}
              title={t`Change tag ${name}`}
              data-testid={`tag-pen-${name}`}
            >
              <Pencil className="size-3 shrink-0" />
            </button>
          }
        />
      )}
      {more && (
        // The rest of the pill is the tag too: its click is the button's, which the keyboard already has.
        <span className="tag-pill-more" onClick={onClick as never}>
          {more}
        </span>
      )}
    </span>
  );
});

/** The × that takes a tag off. */
export function TagRemove({ name, onClick }: { name: string; onClick: () => void }) {
  const { t } = useLingui();
  return (
    <button
      type="button"
      aria-label={t`Remove tag ${name}`}
      onClick={onClick}
      className="rounded p-0.5 text-muted-foreground hover:bg-muted hover:text-foreground pointer-coarse:p-1.5"
    >
      <X className="size-3" />
    </button>
  );
}

/** The + that adds a tag. */
export function TagAdd({ quick }: { quick: Omit<QuickTagProps, 'value'> }) {
  const { t } = useLingui();
  return (
    <QuickTagMenu
      {...quick}
      trigger={
        <button
          type="button"
          aria-label={t`Add tag`}
          title={t`Add tag`}
          data-testid="tag-add"
          className="rounded p-0.5 text-muted-foreground hover:bg-muted hover:text-foreground pointer-coarse:p-1.5"
        >
          <Plus className="size-3.5" />
        </button>
      }
    />
  );
}
