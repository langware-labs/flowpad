import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { matchesProjectQuery, tildePath } from '@src/components/open-project-component/open-project-component';
import { useProjectListSource } from '@src/components/open-project-component/use-project-list-source';
import { useProjectOpener } from '@src/components/open-project-component/use-open-project';
import { Command, CommandInput, CommandItem, CommandList } from '@src/components/ui/command';
import { getProjectDisplayName } from '@src/hooks/use-claude-projects';
import { useIsMobile } from '@src/hooks/use-mobile';
import { usePreference } from '@src/hooks/use-preference';
import { useProjects } from '@src/hooks/use-projects';
import { errorMessage } from '@src/lib/error-message';
import { projectRecencyMs } from '@src/lib/project-recency';
import { PrefKey, Project, type ProjectListItem } from '@sdk';
import { Trans, useLingui } from '@lingui/react/macro';
import { Loader2 } from 'lucide-react';
import { useMemo, useState, type ReactNode } from 'react';
import type { ProjectListMenu } from './project-list-menu';

/** Rows drawn for one query; the rest are counted, and found by typing more. */
const MAX_RESULTS = 50;

const projectName = (project: ProjectListItem) => project.name || getProjectDisplayName(project);

/** The projects matching `q` (trimmed, lowercased), best first: the name starts with it, the name
 *  holds it, only the path does. Within each, the most recently used first. */
export function rankProjects(projects: readonly ProjectListItem[], q: string): ProjectListItem[] {
  const rank = (project: ProjectListItem) => {
    const at = projectName(project).toLowerCase().indexOf(q);
    return at === 0 ? 0 : at > 0 ? 1 : 2;
  };
  return projects
    .filter((project) => matchesProjectQuery(project, q))
    .map((project) => ({ project, rank: rank(project), ms: projectRecencyMs(project) ?? 0 }))
    .sort((a, b) => a.rank - b.rank || b.ms - a.ms)
    .map((row) => row.project);
}

/** The projects Flowpad already holds in memory, as rows of the same list (a tool's own `scratch` folder is not one). */
function knownProjectRows(projects: readonly Project[] | undefined, includeSystem: boolean): ProjectListItem[] {
  return (projects ?? [])
    .filter((p) => !p.scratch && (includeSystem || !p.hidden))
    .map((p) => ({
      id: p.id,
      name: p.displayName,
      encoded_name: '',
      cwd: p.fs_storage_mount_path ?? null,
      session_count: 0,
      modified_at: null,
      last_active_at: projectRecencyMs({ last_active_at: p.last_active_at, modified_at: p.updated_date }),
    }));
}

/**
 * The project list's search line: type to find ANY project on this machine — every workspace,
 * open or not — and Enter opens it. While it holds text the matches take the place of the list
 * (`children`), which stays the open projects of the active workspace.
 */
export function ProjectQuickOpen({ menu, children }: { menu: ProjectListMenu; children: ReactNode }) {
  const { t } = useLingui();
  const isMobile = useIsMobile();
  const [query, setQuery] = useState('');
  const q = query.trim().toLowerCase();
  return (
    <>
      {/* Around the search alone: cmdk takes Enter from everything inside it, the list's buttons included. */}
      <Command shouldFilter={false} className="h-auto rounded-none bg-transparent">
        <CommandInput
          // On a phone the keyboard would cover the list.
          autoFocus={!isMobile}
          value={query}
          onValueChange={setQuery}
          placeholder={t`Search all projects…`}
          className="h-8 py-1"
          data-testid="project-quick-open-input"
        />
        {q ? <QuickOpenResults menu={menu} q={q} /> : null}
      </Command>
      {q ? null : children}
    </>
  );
}

/** Mounted only while there is a query: listing every project scans the disk. */
function QuickOpenResults({ menu, q }: { menu: ProjectListMenu; q: string }) {
  const { t } = useLingui();
  const [showSystem] = usePreference<boolean>(PrefKey.SHOW_SYSTEM_PROJECTS);
  // No `workspace`: every workspace's projects.
  const { projects: listed, isLoading, hub } = useProjectListSource({ enabled: true, includeSystem: showSystem });
  const { projects: known } = useProjects();
  const { ensureProjectAndSetContext, openExistingProject } = useProjectOpener();
  const [openingId, setOpeningId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const ProjectIcon = iconForType(Project.type);

  const matches = useMemo(() => {
    if (hub) return rankProjects(listed, q);
    // The projects in memory answer at once; the disk scan (seconds when cold) adds the ones only it knows.
    const rows = knownProjectRows(known, showSystem);
    const ids = new Set(rows.map((p) => p.id));
    // A project without a folder cannot be opened here.
    return rankProjects([...rows, ...listed.filter((p) => !ids.has(p.id))].filter((p) => p.cwd), q);
  }, [listed, known, showSystem, hub, q]);
  const hiddenCount = matches.length - MAX_RESULTS;

  const open = async (project: ProjectListItem) => {
    if (openingId) return;
    // The project already shown: a no-op, as its row in the list is.
    if (project.id === menu.currentProjectId) {
      menu.setOpen(false);
      return;
    }
    setOpeningId(project.id);
    setError(null);
    try {
      const existing = known?.find((p) => p.id === project.id);
      if (existing) await openExistingProject(existing);
      else await ensureProjectAndSetContext(project.cwd ?? '');
      menu.closeForNavigation();
    } catch (err) {
      setError(errorMessage(err, t`Failed to open project`));
      setOpeningId(null);
    }
  };

  return (
    <>
      <CommandList className="max-h-80 pt-1" data-testid="project-quick-open-results">
        {matches.slice(0, MAX_RESULTS).map((project) => (
          <CommandItem
            key={project.id}
            value={project.id}
            onSelect={() => void open(project)}
            data-testid={`project-quick-open-row-${project.id}`}
          >
            {openingId === project.id ? (
              <Loader2 className="!size-3.5 animate-spin text-muted-foreground" />
            ) : (
              <ProjectIcon className="!size-3.5 text-muted-foreground" />
            )}
            <span className="flex min-w-0 flex-1 flex-col">
              <span className="truncate">{projectName(project)}</span>
              {project.cwd ? (
                <span className="truncate text-[10px] leading-tight text-muted-foreground" title={project.cwd} dir="ltr">
                  {tildePath(project.cwd)}
                </span>
              ) : null}
            </span>
          </CommandItem>
        ))}
        {isLoading ? (
          <div className="flex items-center gap-2 px-2 py-1.5 text-xs text-muted-foreground">
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
            <Trans>Loading…</Trans>
          </div>
        ) : matches.length === 0 ? (
          <div className="px-2 py-1.5 text-xs text-muted-foreground">
            <Trans>No matches</Trans>
          </div>
        ) : null}
        {hiddenCount > 0 ? (
          <p className="px-2 py-1 text-[11px] text-muted-foreground">
            <Trans>+{hiddenCount} more — keep typing to find them</Trans>
          </p>
        ) : null}
      </CommandList>
      {error ? (
        <div role="alert" className="m-1 rounded border border-red-500/60 bg-red-500/10 px-2 py-1 text-xs">
          {error}
        </div>
      ) : null}
    </>
  );
}
