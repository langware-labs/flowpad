import { plural } from '@lingui/core/macro';
import { Trans } from '@lingui/react/macro';
import { ChevronDown } from 'lucide-react';
import { useState } from 'react';
import { AgentPlugin, tabManager, type AgenticProcess } from '@sdk';

import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { Button } from '@src/components/ui/button';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@src/components/ui/dropdown-menu';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';

import { targetName, TargetIcon } from './plugin-words';
import { agentOf, triedIn, tryPlugin, type TryAgent } from './try-plugin';

/** Above a session that tries a plugin: which one, in which agent, and Done, which ends it. Nothing on any other session. */
export function TryPluginBar({ process }: { process: AgenticProcess }) {
  const { navigation } = useDockNavigation();
  const [busy, setBusy] = useState(false);
  const plugin = triedIn(process);
  const projectId = process.project_id;
  if (!plugin || !projectId) return null;
  const Icon = iconForType(AgentPlugin.type);
  const agent = agentOf(process.worker_type);
  const name = <b className="font-medium">{plugin.name}</b>;
  const end = () => tabManager.closeTarget(process.typeId);

  const done = async () => {
    setBusy(true);
    navigation.openDock(DockPointer.forProjectPlugins(projectId, { pluginId: plugin.id }));
    await end();
  };
  const switchTo = async (next: TryAgent) => {
    setBusy(true);
    if (await tryPlugin(navigation, projectId, plugin, next)) await end();
    setBusy(false);
  };

  return (
    <div className="flex flex-shrink-0 items-center gap-2 border-b px-4 py-2 text-sm" data-testid="try-plugin-bar">
      <Icon className="h-4 w-4 shrink-0 text-muted-foreground" />
      <span className="min-w-0 flex-1 truncate">
        {plugin.changes ? (
          <Trans>
            Trying {name} with its{' '}
            {plural(plugin.changes, { one: '# unreleased change', other: '# unreleased changes' })}
          </Trans>
        ) : (
          <Trans>Trying {name}</Trans>
        )}
      </span>
      {agent && (
        <DropdownMenu modal={false}>
          <DropdownMenuTrigger asChild>
            <Button
              size="sm"
              variant="outline"
              disabled={busy || plugin.agents.length < 2}
              data-testid="try-plugin-agent"
            >
              <TargetIcon target={agent} className="h-3.5 w-3.5" />
              {targetName(agent)}
              <ChevronDown className="h-3 w-3" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            {plugin.agents
              .filter((other) => other !== agent)
              .map((other) => (
                <DropdownMenuItem
                  key={other}
                  onSelect={() => void switchTo(other)}
                  data-testid={`try-plugin-in-${other}`}
                >
                  <TargetIcon target={other} />
                  {targetName(other)}
                </DropdownMenuItem>
              ))}
          </DropdownMenuContent>
        </DropdownMenu>
      )}
      <Button size="sm" variant="outline" disabled={busy} onClick={() => void done()} data-testid="try-plugin-done">
        <Trans>Done</Trans>
      </Button>
    </div>
  );
}
