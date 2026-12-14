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

import { AgentNeedMarks } from './AgentNeedMarks';
import { DeployedAgentChatPanel } from './DeployedAgentChatPanel';
import type { SecretRow } from './project-secrets';

/** One title strip for the three cards, so their dividers line up. */
const CARD_TITLE = 'flex h-10 shrink-0 items-center border-b border-input px-3 text-sm font-medium';

export function AgentIdeTab({
  agent,
  local,
  instructions,
  built,
  needs,
  onOpenEnv,
  title,
  onDetails,
  canDeploy,
  onDeploy,
  onChanged,
}: {
  agent: Agent;
  /** The agent's deployment on this computer, when it runs here. */
  local: Deployment | null;
  /** The instructions editor, as the Instructions tab draws it. */
  instructions: ReactNode;
  /** The agent has instructions: the builder has written something to run. */
  built: boolean;
  /** The agent's credentials and whether each is set. */
  needs: SecretRow[];
  /** Opens the Env tab, where a missing value is set. */
  onOpenEnv: () => void;
  title: string;
  /** Opens the agent's Summary, where its settings, env and deployments are. */
  onDetails: () => void;
  canDeploy: boolean;
  onDeploy: () => void;
  onChanged: () => void | Promise<void>;
}) {
  const { t } = useLingui();
  const [busy, setBusy] = useState(false);
  // Said beside Run / Pause: a notification is only for a message arriving.
  const [toggleFailure, setToggleFailure] = useState<string | null>(null);

  const toggle = async () => {
    if (!agent.project_id) return;
    setBusy(true);
    setToggleFailure(null);
    try {
      if (local) await local.delete();
      else
        await (Project.getByIdFromCache<Project>(agent.project_id) ?? new Project({ id: agent.project_id })).deploy({
          provider: 'local',
          mainAgentId: `${Agent.type}-${agent.id}`,
        });
      await onChanged();
    } catch (e) {
      const reason = errorMessage(e, '');
      setToggleFailure(
        reason
          ? t`Could not change whether the agent runs here: ${reason}`
          : t`Could not change whether the agent runs here.`,
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col gap-3" data-testid="agent-ide">
      <div className="flex items-center gap-3">
        <span className="text-lg font-semibold" data-testid="agent-ide-title">
          {built ? title : <Trans>New agent</Trans>}
        </span>
        <span className="text-xs text-muted-foreground" data-testid="agent-ide-status">
          {!built ? (
            <Trans>○ Not built yet</Trans>
          ) : local ? (
            <Trans>Running on this computer</Trans>
          ) : (
            <Trans>Paused — not running</Trans>
          )}
        </span>
        <div className="ms-auto flex items-center gap-2">
          <Button variant="ghost" size="sm" onClick={onDetails} data-testid="agent-ide-details">
            <Trans>Details</Trans>
          </Button>
          {toggleFailure && (
            <span className="text-xs text-destructive" role="alert" data-testid="agent-ide-run-failure">
              {toggleFailure}
            </span>
          )}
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
        </div>
      </div>
      <AgentNeedMarks rows={needs} onOpen={onOpenEnv} />
      <div className="grid min-h-0 flex-1 grid-cols-3 gap-3">
        <div className="flex min-h-48 flex-col overflow-y-auto rounded-md border border-input text-sm">
          <span className={CARD_TITLE}>
            <Trans>Instructions</Trans>
          </span>
          {instructions}
        </div>
        <div className="flex min-h-48 flex-col overflow-hidden rounded-md border border-input">
          <span className={CARD_TITLE}>
            <Trans>Chat with the agent</Trans>
          </span>
          {local ? (
            <DeployedAgentChatPanel agent={agent} deployment={local} trying />
          ) : (
            <p className="m-auto px-4 text-center text-xs text-muted-foreground">
              {built ? <Trans>Run the agent to talk to it here.</Trans> : <Trans>Nothing to talk to yet.</Trans>}
            </p>
          )}
        </div>
        <div
          className="flex min-h-48 flex-col gap-1 rounded-md border border-input pb-3 text-sm [&>:not(:first-child)]:px-3"
          data-testid="agent-ide-card-status"
        >
          <span className={CARD_TITLE}>
            <Trans>Status</Trans>
          </span>
          {!built ? (
            <span className="text-xs text-muted-foreground">
              <Trans>No agent yet.</Trans>
            </span>
          ) : (
            <>
              <span className="flex h-9 shrink-0 items-center border-b border-input text-xs">
                <Trans>
                  Where: <b>This computer</b> (local)
                </Trans>
              </span>
              <span className="text-xs text-muted-foreground">
                {local ? <Trans>State: running</Trans> : <Trans>State: paused</Trans>}
              </span>
              {needs.map((row) =>
                row.status === 'set' ? (
                  <span key={row.name} className="text-xs text-muted-foreground">
                    <Trans>{row.name}: connected</Trans>
                  </span>
                ) : (
                  <span key={row.name} className="text-xs text-amber-500">
                    <Trans>⚠ {row.name} — required, not set</Trans>
                  </span>
                ),
              )}
              <span className="mt-auto text-xs text-muted-foreground">
                <Trans>Happy with it? Deploy… puts it on a machine that keeps running.</Trans>
              </span>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
