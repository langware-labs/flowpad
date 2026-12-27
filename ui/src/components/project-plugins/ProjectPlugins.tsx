import { plural, t } from '@lingui/core/macro';
import { Trans } from '@lingui/react/macro';
import { AgentPlugin, type PluginSummary } from '@sdk';

import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { ItemChip, StatePill } from '@src/components/items/ItemCard';
import { RowShell } from '@src/components/project-deployments/DeploymentRow';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';

import { byNeed, countsLine, pluginPill, when } from './plugin-words';
import { useProjectPlugins } from './use-plugin';

function subOf(plugin: PluginSummary): string {
  if (!plugin.version) {
    const made = when(plugin.created_at);
    return made ? `${countsLine(plugin.counts)} · ${t`made ${made}`}` : countsLine(plugin.counts);
  }
  if (!plugin.changes) return t`Everything is released`;
  const changes = plural(plugin.changes, { one: '# change not released', other: '# changes not released' });
  if (!plugin.to_fix) return changes;
  return `${changes} · ${plural(plugin.to_fix, { one: '# thing to fix first', other: '# things to fix first' })}`;
}

/** The project's plugins, last on its Home: each one's state and version, and the way into its page. Nothing at
 *  all in a project that makes none. */
export function ProjectPlugins({ projectId }: { projectId: string }) {
  const { navigation } = useDockNavigation();
  const { data: plugins = [] } = useProjectPlugins(projectId);
  if (!plugins.length) return null;
  return (
    <section data-testid="project-home-plugins">
      <h3 className="mb-2 text-sm font-semibold">
        {plugins.length === 1 ? <Trans>Plugin</Trans> : <Trans>Plugins</Trans>}
      </h3>
      <ul className="flex flex-col divide-y rounded-md border">
        {byNeed(plugins).map((plugin) => (
          <RowShell
            key={plugin.id}
            Icon={iconForType(AgentPlugin.type)}
            name={plugin.name}
            state={
              <>
                <StatePill {...pluginPill(plugin.state)} />
                {plugin.version && <ItemChip>{plugin.version}</ItemChip>}
              </>
            }
            sub={subOf(plugin)}
            onOpen={() => navigation.openDock(DockPointer.forProjectPlugins(projectId, { pluginId: plugin.id }))}
            testId={`project-plugin-row-${plugin.name}`}
          />
        ))}
      </ul>
    </section>
  );
}
