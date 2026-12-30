import { Project } from '@sdk';
import { useThingIcon } from '@src/components/graph-view/ui/ShownEntityIcon';
import { cn } from '@src/lib/utils';

/** A project's icon in a list, a menu or a chip: its own in its own colour, else the default one (also with no project). */
export function ProjectIcon({ projectId, className }: { projectId?: string | null; className?: string }) {
  const Icon = useThingIcon()(Project.type, { id: projectId });
  return <Icon className={cn('h-3.5 w-3.5 shrink-0 text-muted-foreground', className)} aria-hidden />;
}
