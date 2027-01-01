import { plural, t } from '@lingui/core/macro';
import { Trans } from '@lingui/react/macro';
import { ChevronDown, FileJson, MoreHorizontal, Play, Tag, Trash2 } from 'lucide-react';
import { useState } from 'react';
import { AgentPlugin, type PluginView, type Project } from '@sdk';

import { showDeleteAssetModal } from '@src/components/assets/delete-asset-modal';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { ItemChip, StatePill } from '@src/components/items/ItemCard';
import { Button } from '@src/components/ui/button';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@src/components/ui/dropdown-menu';
import { ScreenLoading } from '@src/components/ui/screen-loading';
import { Tabs, TabsList, TabsTrigger } from '@src/components/ui/tabs';
import { errorMessage } from '@src/lib/error-message';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';

import { PluginChecks } from './PluginChecks';
import { PluginContents } from './PluginContents';
import { PluginReleases } from './PluginReleases';
import { PluginSettings } from './PluginSettings';
import { Heads } from './plugin-ui';
import { pluginPill, targetName, TargetIcon } from './plugin-words';
import { ReleaseDialog } from './ReleaseDialog';
import { agentsToTry, tryPlugin, type TryAgent } from './try-plugin';
import { usePluginView } from './use-plugin';

const TAB_OPTION = 'tab';
type PageTab = 'contents' | 'checks' | 'releases' | 'settings';

/** Why Release is off, or '' when it can go out. */
function whyNot(plugin: PluginView): string {
  if (plugin.releasing) return t`${plugin.releasing} is going out`;
  if (plugin.to_fix) return plural(plugin.to_fix, { one: 'Fix # thing first', other: 'Fix # things first' });
  if (plugin.version && !plugin.changes) return t`Everything is released`;
  return '';
}

/**
 * One plugin's page (`/dock/project/<id>/project-plugins?plugin=<id>`): what it is and how it is doing, Release, then
 * four tabs: what is in it and which agent gets it, what to fix, what was released, and its settings.
 */
export function PluginPage({ project, pluginId }: { project: Project; pluginId: string }) {
  const { navigation, currentDock } = useDockNavigation();
  const projectId = String(project.id);
  const { data: plugin, error } = usePluginView(projectId, pluginId);
  const [releasing, setReleasing] = useState(false);
  const asked = currentDock?.options?.[TAB_OPTION];
  const tab: PageTab = asked === 'checks' || asked === 'releases' || asked === 'settings' ? asked : 'contents';
  const openTab = (next: string) =>
    navigation.openDock(DockPointer.forProjectPlugins(projectId, { pluginId, tab: next === 'contents' ? null : next }));

  if (!plugin) {
    return error ? (
      <p className="py-12 text-center text-sm text-muted-foreground" data-testid="project-plugin-gone">
        {errorMessage(error, t`This plugin is not here any more.`)}
      </p>
    ) : (
      <ScreenLoading />
    );
  }

  const Icon = iconForType(AgentPlugin.type);
  const why = whyNot(plugin);
  const row = AgentPlugin.getByIdFromCache?.(pluginId) as AgentPlugin | null | undefined;
  const file = row?.asset_ref;
  const remove = () =>
    showDeleteAssetModal({
      name: plugin.name,
      description: t`This deletes its plugin.json. The skills and the other parts stay in the project, and released versions stay where they are.`,
      onConfirm: () => new AgentPlugin({ id: pluginId }).delete(),
      onAfterDelete: () => navigation.openDock(DockPointer.forProject(projectId)),
    });

  return (
    <section className="flex flex-col gap-4" data-testid="project-plugin">
      <header className="flex items-start gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex items-center gap-2.5">
            <Icon className="h-5 w-5 shrink-0 text-muted-foreground" />
            <h1 className="truncate text-lg font-semibold">{plugin.name}</h1>
            <span data-testid="plugin-state">
              <StatePill {...pluginPill(plugin.state)} />
            </span>
            {plugin.version && <ItemChip>{plugin.version}</ItemChip>}
          </div>
          <p className="mt-0.5 text-xs text-muted-foreground">
            <bdi>{plugin.description}</bdi>
          </p>
        </div>
        <div className="flex shrink-0 items-center gap-2">
          <TryPlugin projectId={projectId} plugin={plugin} />
          {/* The reason sits on the wrapper: a disabled button takes no hover. */}
          <span title={why || undefined}>
            <Button size="sm" disabled={!!why} onClick={() => setReleasing(true)} data-testid="plugin-release">
              <Tag className="h-3.5 w-3.5" />
              <Trans context="to release a plugin">Release</Trans>
            </Button>
          </span>
          <DropdownMenu modal={false}>
            <DropdownMenuTrigger asChild>
              <Button
                variant="ghost"
                size="icon"
                className="h-8 w-8 text-muted-foreground"
                aria-label={t`More`}
                title={t`More`}
                data-testid="plugin-menu"
              >
                <MoreHorizontal className="h-4 w-4" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end" className="min-w-48">
              {file && (
                <DropdownMenuItem onSelect={() => navigation.openDock(DockPointer.forFile(file))}>
                  <FileJson />
                  <Trans>Open plugin.json</Trans>
                </DropdownMenuItem>
              )}
              <DropdownMenuItem className="text-destructive" onSelect={remove} data-testid="plugin-delete">
                <Trash2 />
                <Trans>Delete</Trans>
              </DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
      </header>
      {tab === 'contents' && plugin.to_fix > 0 && (
        <Heads
          testId="plugin-to-fix"
          action={
            <Button size="sm" variant="outline" onClick={() => openTab('checks')} data-testid="plugin-see-checks">
              <Trans>See them</Trans>
            </Button>
          }
        >
          {plugin.version && plugin.changes > 0 && (
            <>{plural(plugin.changes, { one: '# change is not released.', other: '# changes are not released.' })} </>
          )}
          {plural(plugin.to_fix, { one: '# thing to fix first.', other: '# things to fix first.' })}
        </Heads>
      )}
      <Tabs value={tab} onValueChange={openTab}>
        <TabsList>
          <TabsTrigger value="contents" data-testid="plugin-tab-contents">
            <Trans>Contents</Trans>
          </TabsTrigger>
          <TabsTrigger value="checks" data-testid="plugin-tab-checks">
            <Trans>Checks</Trans>
            {plugin.to_fix > 0 && (
              <span className="ms-1.5 rounded-full bg-amber-500/15 px-1.5 text-[11px] text-amber-500">
                {plugin.to_fix}
              </span>
            )}
          </TabsTrigger>
          <TabsTrigger value="releases" data-testid="plugin-tab-releases">
            <Trans>Releases</Trans>
          </TabsTrigger>
          <TabsTrigger value="settings" data-testid="plugin-tab-settings">
            <Trans>Settings</Trans>
          </TabsTrigger>
        </TabsList>
      </Tabs>
      <div className="flex flex-col gap-5">
        {tab === 'contents' && <PluginContents projectId={projectId} plugin={plugin} />}
        {tab === 'checks' && <PluginChecks projectId={projectId} plugin={plugin} />}
        {tab === 'releases' && <PluginReleases projectId={projectId} plugin={plugin} />}
        {tab === 'settings' && <PluginSettings project={project} plugin={plugin} />}
      </div>
      {releasing && (
        <ReleaseDialog
          projectId={projectId}
          plugin={plugin}
          onClose={() => setReleasing(false)}
          onStarted={() => openTab('releases')}
        />
      )}
    </section>
  );
}

/** Use it before it is released: a click opens the first agent it is made for, the arrow the others. */
function TryPlugin({ projectId, plugin }: { projectId: string; plugin: PluginView }) {
  const { navigation } = useDockNavigation();
  const [busy, setBusy] = useState(false);
  const agents = agentsToTry(plugin.made_for);
  if (!agents.length || !plugin.parts.length) return null;
  const run = async (agent: TryAgent) => {
    setBusy(true);
    await tryPlugin(
      navigation,
      projectId,
      { id: plugin.id, name: plugin.name, changes: plugin.changes, agents },
      agent,
    );
    setBusy(false);
  };
  return (
    <div className="flex">
      <Button
        size="sm"
        variant="outline"
        className={agents.length > 1 ? 'rounded-e-none border-e-0 pe-1.5' : undefined}
        disabled={busy}
        onClick={() => void run(agents[0])}
        data-testid="plugin-try"
      >
        <Play className="h-3.5 w-3.5" />
        <Trans>Try it</Trans>
      </Button>
      {agents.length > 1 && (
        <DropdownMenu modal={false}>
          <DropdownMenuTrigger asChild>
            <Button
              size="sm"
              variant="outline"
              className="rounded-s-none border-s-0 px-2"
              disabled={busy}
              aria-label={t`Try it in`}
              title={t`Try it in`}
              data-testid="plugin-try-in"
            >
              <ChevronDown className="h-3.5 w-3.5" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            {agents.map((agent) => (
              <DropdownMenuItem key={agent} onSelect={() => void run(agent)} data-testid={`plugin-try-${agent}`}>
                <TargetIcon target={agent} />
                {targetName(agent)}
              </DropdownMenuItem>
            ))}
          </DropdownMenuContent>
        </DropdownMenu>
      )}
    </div>
  );
}
