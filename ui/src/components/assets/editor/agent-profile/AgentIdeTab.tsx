/**
 * The agent's workbench: its instructions, a chat with it running on this computer, and its status — with Run / Pause
 * (the project's one local deployment) and Deploy…, which opens the deployment wizard. What a person looks at right
 * after the agent is built, before it goes anywhere else.
 */
import { useState, type ReactNode } from 'react';
import { Loader2, Pause, Play, Rocket } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import { Agent, Project, type Deployment } from '@sdk';

import { Button } from '@src/components/ui/button';
import { errorMessage } from '@src/lib/error-message';
import { notify } from '@src/notifications';

import { DeployedAgentChatPanel } from './DeployedAgentChatPanel';

export function AgentIdeTab({
  agent,
  local,
  instructions,
  canDeploy,
  onDeploy,
  onChanged,
}: {
  agent: Agent;
  /** The agent's deployment on this computer, when it runs here. */
  local: Deployment | null;
  /** The instructions editor, as the Instructions tab draws it. */
  instructions: ReactNode;
  canDeploy: boolean;
  onDeploy: () => void;
  onChanged: () => void | Promise<void>;
}) {
  const { t } = useLingui();
  const [busy, setBusy] = useState(false);

  const toggle = async () => {
    if (!agent.project_id) return;
    setBusy(true);
    try {
      if (local) await local.delete();
      else
        await new Project({ id: agent.project_id }).deploy({
          provider: 'local',
          mainAgentId: `${Agent.type}-${agent.id}`,
        });
      await onChanged();
    } catch (e) {
      const failure = t`Could not change whether the agent runs here`;
      notify.error({ title: failure, message: errorMessage(e, failure), forceToast: true });
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3" data-testid="agent-ide">
      <div className="flex items-center gap-2">
        <Button
          size="sm"
          variant={local ? 'outline' : 'default'}
          disabled={busy || !agent.project_id}
          onClick={() => void toggle()}
          data-testid="agent-ide-run"
        >
          {busy ? (
            <Loader2 className="me-1.5 h-3.5 w-3.5 animate-spin" />
          ) : local ? (
            <Pause className="me-1.5 h-3.5 w-3.5" />
          ) : (
            <Play className="me-1.5 h-3.5 w-3.5" />
          )}
          {local ? <Trans>Pause</Trans> : <Trans>Run</Trans>}
        </Button>
        {canDeploy && (
          <Button size="sm" variant="outline" onClick={onDeploy} data-testid="agent-ide-deploy">
            <Rocket className="me-1.5 h-3.5 w-3.5" />
            <Trans>Deploy…</Trans>
          </Button>
        )}
        <span className="text-xs text-muted-foreground" data-testid="agent-ide-status">
          {local ? <Trans>Running on this computer</Trans> : <Trans>Not running — press Run to try it here</Trans>}
        </span>
      </div>
      <div className="grid min-h-0 flex-1 grid-cols-2 gap-3">
        <div className="flex min-h-48 flex-col overflow-y-auto rounded-md border border-input text-sm">
          {instructions}
        </div>
        <div className="flex min-h-48 flex-col overflow-hidden rounded-md border border-input">
          {local ? (
            <DeployedAgentChatPanel agent={agent} deployment={local} />
          ) : (
            <p className="m-auto px-4 text-center text-xs text-muted-foreground">
              <Trans>Run the agent to talk to it here.</Trans>
            </p>
          )}
        </div>
      </div>
    </div>
  );
}
