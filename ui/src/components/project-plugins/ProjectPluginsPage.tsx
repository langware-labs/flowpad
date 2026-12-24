import { Trans } from '@lingui/react/macro';
import { Plus } from 'lucide-react';
import { useState } from 'react';
import { AgentPlugin, dataContext, PROJECT_PLUGIN_PARAM, type Project } from '@sdk';

import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { Button } from '@src/components/ui/button';
import { useDockNavigation } from '@src/navigation/useDockNavigation';

import { NewPluginDialog } from './NewPluginDialog';
import { PluginPage } from './PluginPage';
import { ProjectPlugins } from './ProjectPlugins';
import { PublishedPluginView } from './PublishedPluginView';
import { useProjectPlugins } from './use-plugin';

/**
 * The plugins a project makes (`/dock/project/<id>/project-plugins`); `?plugin=<id>` is one plugin's page. Both are
 * the URL's: a click only navigates. A plugin is made from the project's files, so where those are not (the hub) its
 * page is the released one.
 */
export function ProjectPluginsPage({ project }: { project: Project }) {
  const { currentDock } = useDockNavigation();
  const pluginId = currentDock?.options?.[PROJECT_PLUGIN_PARAM];
  if (pluginId && !dataContext.caps.localFiles) {
    return (
      <div className="mx-auto flex max-w-4xl flex-col gap-6">
        <PublishedPluginView typeid={`${AgentPlugin.type}-${pluginId}`} notFound={<NoPlugin />} />
      </div>
    );
  }
  return pluginId ? (
    <PluginPage key={pluginId} project={project} pluginId={pluginId} />
  ) : (
    <AllPlugins projectId={String(project.id)} />
  );
}

function NoPlugin() {
  const Icon = iconForType(AgentPlugin.type);
  return (
    <div className="flex flex-col items-center gap-2 py-12 text-center">
      <Icon className="h-6 w-6 text-muted-foreground" />
      <p className="text-sm font-medium">
        <Trans>This project makes no plugin</Trans>
      </p>
      <p className="max-w-md text-sm text-muted-foreground">
        <Trans>
          A plugin gives other people this project's skills, servers and commands, in the coding agent they use.
        </Trans>
      </p>
    </div>
  );
}

function AllPlugins({ projectId }: { projectId: string }) {
  const [making, setMaking] = useState(false);
  const { data: plugins, isLoading } = useProjectPlugins(projectId);
  return (
    <div className="flex flex-col gap-4" data-testid="project-plugins">
      {dataContext.caps.localFiles && (
        <div className="flex justify-end">
          <Button size="sm" onClick={() => setMaking(true)} data-testid="project-plugins-new">
            <Plus className="h-3.5 w-3.5" />
            <Trans>New plugin</Trans>
          </Button>
        </div>
      )}
      <ProjectPlugins projectId={projectId} />
      {!isLoading && !plugins?.length && <NoPlugin />}
      <NewPluginDialog open={making} onOpenChange={setMaking} projectId={projectId} />
    </div>
  );
}
