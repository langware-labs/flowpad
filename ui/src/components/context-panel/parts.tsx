/** Rows, table and section header shared by the conversation and entity context panels. */
import type { LucideIcon } from 'lucide-react';

/** Title-case the type slug for human-friendly type labels in tables. */
export function humanType(type: string): string {
  return type.charAt(0).toUpperCase() + type.slice(1).replace(/_/g, ' ');
}

export function SectionHeader({ title, icon: Icon }: { title: string; icon?: LucideIcon }) {
  return (
    <div className="mb-1.5 flex items-center gap-1.5">
      {Icon && <Icon className="h-3 w-3 text-foreground" aria-hidden="true" />}
      <span className="text-[11px] font-semibold uppercase tracking-wide text-foreground">{title}</span>
    </div>
  );
}

export function ContextTable({ children }: { children: React.ReactNode }) {
  return <div className="divide-y divide-border rounded border border-border bg-background">{children}</div>;
}

export function Row({
  icon: Icon,
  type,
  name,
  isHighlighted,
  onFocus,
  focusTitle,
  children,
}: {
  icon: LucideIcon;
  type: string;
  name: string;
  /** Subtle ring on the row when its origin message is the selected one. */
  isHighlighted?: boolean;
  /** Click on the icon/type/name cluster fires this — used to pop the
   *  conversation back to the message that introduced this entity. The action
   *  buttons rendered as `children` keep their native behavior (navigation,
   *  edit, etc.) and don't trigger this. */
  onFocus?: () => void;
  /** Tooltip + aria-label for the focus button. */
  focusTitle?: string;
  children: React.ReactNode;
}) {
  const clickable = !!onFocus;
  const focusInner = (
    <>
      <Icon className="h-3 w-3 shrink-0 text-muted-foreground" />
      <span className="shrink-0 text-muted-foreground">{type}</span>
      <span className="min-w-0 flex-1 truncate text-foreground" title={name}>
        {name}
      </span>
    </>
  );
  return (
    <div
      className={`flex items-center gap-2 px-2 py-1.5 text-[11px] transition-colors ${
        isHighlighted ? 'bg-muted/30 ring-1 ring-inset ring-ring/40' : ''
      }`}
    >
      {clickable ? (
        <button
          type="button"
          onClick={onFocus}
          title={focusTitle}
          aria-label={focusTitle ?? `Reveal ${type}: ${name}`}
          className="flex min-w-0 flex-1 items-center gap-2 rounded text-start transition-colors hover:bg-muted/40"
        >
          {focusInner}
        </button>
      ) : (
        <div className="flex min-w-0 flex-1 items-center gap-2">{focusInner}</div>
      )}
      <div className="flex shrink-0 items-center gap-1">{children}</div>
    </div>
  );
}

interface RowActionBaseProps {
  title?: string;
  disabled?: boolean;
  children: React.ReactNode;
}
type RowActionProps = RowActionBaseProps &
  (
    | { as?: 'button'; onClick: () => void; href?: never; target?: never; rel?: never }
    | { as: 'a'; href: string; target?: string; rel?: string; onClick?: () => void }
  );

export function RowAction(props: RowActionProps) {
  const className =
    'inline-flex items-center gap-1 rounded px-1.5 py-0.5 text-[10px] text-muted-foreground transition-colors hover:bg-muted hover:text-foreground disabled:opacity-50';
  if (props.as === 'a') {
    const { href, target, rel, title, children, onClick } = props;
    return (
      <a href={href} target={target} rel={rel} title={title} onClick={onClick} className={className}>
        {children}
      </a>
    );
  }
  const { onClick, title, disabled, children } = props;
  return (
    <button type="button" onClick={onClick} title={title} disabled={disabled} className={className}>
      {children}
    </button>
  );
}

export function EmptyHint({ text }: { text: string }) {
  return (
    <div className="rounded border border-dashed border-border px-2 py-2 text-center text-[11px] italic text-muted-foreground/70">
      {text}
    </div>
  );
}
