import { Trans } from '@lingui/react/macro';
import { Agent, FSRef, isAbsoluteMachinePath, type AgenticProcess } from '@sdk';
import { memo, useMemo } from 'react';

import { AgentAvatar } from '@src/components/agents/AgentAvatar';
import { useAgentLauncher } from '@src/components/agents/use-agent-launcher';
import { isPublicPlace, useAgentPlaces } from '@src/components/assets/editor/agent-profile/use-agent-places';
import type { TurnFile } from '@src/components/floating-chat/turnFiles';
import { Button } from '@src/components/ui/button';
import { useEntityByPath } from '@src/hooks/use-entity-by-path';
import { LOCAL_COMPUTE_NODE } from '@src/navigation/asset-doc-types';
import { useDockNavigation } from '@src/navigation/useDockNavigation';

/** The file whose creation means "this turn built an agent". */
const AGENT_FILE = 'agent.json';

/** The agents a turn built: the `agent.json` files it created. */
export function builtAgentFiles(files: readonly TurnFile[]): TurnFile[] {
  return files.filter((f) => f.kind === 'file_write' && f.name === AGENT_FILE && isAbsoluteMachinePath(f.path));
}

/**
 * The card a chat shows under the turn that built an agent: who it is, whether it
 * runs anywhere yet, and the two next steps — open its page, or chat with it.
 * Renders nothing until the agent is indexed (the build indexes it in the same turn).
 */
export const BuiltAgentCard = memo(function BuiltAgentCard({
  file,
  process,
}: {
  file: TurnFile;
  process?: AgenticProcess | null;
}) {
  const fsRef = useMemo(() => new FSRef(file.path, LOCAL_COMPUTE_NODE), [file.path]);
  const { entity: agent } = useEntityByPath<Agent>(Agent.type, fsRef);
  const { places } = useAgentPlaces(agent);
  const { navigation } = useDockNavigation();
  const { launch, busyId } = useAgentLauncher();
  if (!agent) return null;

  const title = agent.displayName;
  // The Deployments section's own rule: an invite (public) place is not a machine it runs on.
  const deployed = (places ?? []).some((p) => !isPublicPlace(p.deployment));

  return (
    <div className="my-2 max-w-md rounded-xl border border-border bg-card p-4" data-testid="built-agent-card">
      <div className="flex items-center gap-3">
        <AgentAvatar agent={agent} className="h-12 w-12 text-lg" glyphClassName="h-6 w-6 text-2xl" />
        <div className="min-w-0 flex-1">
          <div className="truncate text-base font-semibold text-foreground">{title}</div>
          {places !== null && (
            <div className="text-xs text-muted-foreground" data-testid="built-agent-card-status">
              {deployed ? <Trans>Agent · Deployed</Trans> : <Trans>Agent · Not deployed yet</Trans>}
            </div>
          )}
        </div>
      </div>
      {agent.description && <p className="mt-3 text-sm text-muted-foreground">{agent.description}</p>}
      <div className="mt-3 flex flex-wrap gap-2">
        <Button size="sm" onClick={() => navigation.openDock(agent.dockPointer)} data-testid="built-agent-card-open">
          <Trans>Open {title}</Trans>
        </Button>
        <Button
          size="sm"
          variant="outline"
          disabled={!agent.enabled || !!busyId}
          onClick={() => void launch(agent, process?.project_id ?? null)}
          data-testid="built-agent-card-chat"
        >
          <Trans>Chat</Trans>
        </Button>
      </div>
    </div>
  );
});
