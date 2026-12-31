import { forwardRef, type ComponentPropsWithoutRef, type ReactNode } from 'react';
import { ChevronDown, Loader2 } from 'lucide-react';
import { canSetIcon, EntityIconPicker } from '@src/components/icons/EntityIconPicker';
import { useProject } from '@src/hooks/use-project-name';
import { cn } from '@src/lib/utils';
import { ProjectIcon } from './ProjectIcon';

interface ProjectIconChipProps extends Omit<ComponentPropsWithoutRef<'button'>, 'type' | 'children'> {
  /** None: the default project icon alone, or with `empty` beside it. */
  projectId: string | null | undefined;
  /** What the chip says while there is no project ("Set project"). */
  empty?: ReactNode;
  /** The name is a button (it has a handler): show that it opens something. */
  chevron?: boolean;
  /** Something is on its way: a spinner in the icon's place. */
  busy?: boolean;
  /** The small one, inside a line of text. */
  small?: boolean;
}

/**
 * A project as a chip: its own icon in its own colour (docs/icons.md), and its name. Two places to press: the icon opens
 * the icon picker, as a tab's does, and the name does what the caller says (`onClick`, or a menu trigger around the chip);
 * without either it is text. Everything not named above goes to the name.
 */
export const ProjectIconChip = forwardRef<HTMLButtonElement, ProjectIconChipProps>(function ProjectIconChip(
  { projectId, empty, chevron, busy, small, className, title, ...name },
  ref,
) {
  const project = useProject(projectId);
  if (projectId && !project) return null;

  const size = small ? 'size-3' : 'size-3.5';
  const glyph = busy ? (
    <Loader2 className={cn(size, 'shrink-0 animate-spin')} aria-hidden />
  ) : (
    <ProjectIcon projectId={projectId} className={size} />
  );
  const label = project ? project.displayName : empty;
  const body = (
    <>
      {!project && glyph}
      {label && <span className="truncate">{label}</span>}
      {chevron && <ChevronDown className="size-3 shrink-0 text-muted-foreground" aria-hidden />}
    </>
  );
  const acts = !!(name.onClick || name.onPointerDown);
  const segment = cn('inline-flex h-full min-w-0 items-center gap-1.5', small ? 'pe-1' : 'pe-2', !project && 'ps-2');
  return (
    <span
      className={cn(
        'inline-flex max-w-52 items-center rounded border border-border bg-muted/40 text-foreground',
        small ? 'h-[18px] text-[10px] font-semibold' : 'h-7 text-xs font-medium',
        !project && 'border-dashed bg-transparent text-muted-foreground',
        className,
      )}
      data-testid="project-icon-chip"
    >
      {project &&
        (canSetIcon(project) && !busy ? (
          <EntityIconPicker
            typeId={project.typeId}
            testId="project-chip-icon"
            className={cn('h-full rounded-s hover:bg-accent', small ? 'px-1' : 'pe-1.5 ps-2')}
          >
            {glyph}
          </EntityIconPicker>
        ) : (
          <span className={small ? 'px-1' : 'pe-1.5 ps-2'}>{glyph}</span>
        ))}
      {acts ? (
        <button
          {...name}
          ref={ref}
          type="button"
          title={title}
          className={cn(segment, 'rounded-e transition-colors enabled:hover:bg-accent disabled:cursor-default')}
        >
          {body}
        </button>
      ) : (
        <span className={segment} title={title ?? project?.displayName}>
          {body}
        </span>
      )}
    </span>
  );
});
