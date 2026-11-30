/**
 * A desk's Settings rows for who answers and who it welcomes: "New sign-ups" (the hub opens each new person's welcome
 * ticket here), "Answers" (the support agent's reply mode) and "Support agent" (the agent that owns this desk's
 * channel, its deployment's state, and Deploy — the project's own New deployment dialog, preset to that agent).
 */
import { useCallback, useEffect, useMemo, useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import {
  Agent,
  AgentReplyMode,
  DataSource,
  Deployment,
  Project,
  QueryRequest,
  TypeId,
  setWelcomeDesk,
  welcomeDesk,
  type WelcomeDeskState,
} from '@sdk';
import { isHubOnly } from '@sdk/utils/hub-runtime';
import { Button } from '@src/components/ui/button';
import { Switch } from '@src/components/ui/switch';
import { StatePill } from '@src/components/items/ItemCard';
import { deploymentRowState } from '@src/components/items/item-state';
import { NewDeploymentDialog } from '@src/components/assets/editor/agent-profile/NewDeploymentDialog';
import { useEntitiesQuery, useEntity } from '@src/hooks/entity-hooks';

const HELP_DESK_DRIVER = 'helpdesk';

/** The desk a help-desk source answers: its config names it by id, or as a picked choice `{id, name}`. */
function deskOf(source: DataSource): string {
  const desk = (source.config as { desk_project_id?: string | { id?: string } }).desk_project_id;
  return typeof desk === 'string' ? desk : (desk?.id ?? '');
}

export function DeskWelcomeSettings({ deskId, row }: { deskId: string; row: string }) {
  const { t } = useLingui();
  const [welcome, setWelcome] = useState<WelcomeDeskState | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let current = true;
    welcomeDesk(deskId)
      .then((state) => current && setWelcome(state))
      .catch(() => current && setWelcome(null));
    return () => void (current = false);
  }, [deskId]);

  const toggle = useCallback(
    async (next: boolean) => {
      setBusy(true);
      try {
        setWelcome(await setWelcomeDesk(deskId, next));
      } finally {
        setBusy(false);
      }
    },
    [deskId],
  );

  return (
    <>
      {welcome && (welcome.can_set || welcome.welcome) && (
        <div className={row} data-testid="help-desk-welcome">
          <span className="w-32 shrink-0 text-muted-foreground">
            <Trans>New sign-ups</Trans>
          </span>
          <span className="flex-1">
            <Trans>Open a welcome ticket here</Trans>
          </span>
          <Switch
            checked={welcome.welcome}
            disabled={busy || !welcome.can_set}
            onCheckedChange={(next) => void toggle(next)}
            aria-label={t`New sign-ups open a welcome ticket here`}
            data-testid="help-desk-welcome-switch"
          />
        </div>
      )}
      {!isHubOnly() && <DeskAgentRows deskId={deskId} row={row} />}
    </>
  );
}

/** The agent answering this desk on this machine: the one that owns a help-desk channel on it. */
function DeskAgentRows({ deskId, row }: { deskId: string; row: string }) {
  const [deployOpen, setDeployOpen] = useState(false);
  const sourcesRequest = useMemo(
    () =>
      new QueryRequest({
        type: DataSource.type,
        query: { match: { provider: HELP_DESK_DRIVER } },
        name: 'DeskWelcomeSettings.sources',
      }),
    [],
  );
  const { data: sources = [] } = useEntitiesQuery<DataSource>(sourcesRequest);
  const owner = sources.find(
    (s) =>
      deskOf(s) === deskId &&
      (s.owner ?? '').startsWith(`${Agent.type}-`),
  )?.owner;
  const { data: agent } = useEntity<Agent>(owner ? new TypeId(owner) : null);
  const projectId = agent?.project_id ?? null;
  const projectTypeId = useMemo(() => (projectId ? new TypeId(Project.type, projectId) : null), [projectId]);
  const { data: project } = useEntity<Project>(projectTypeId);
  const deploymentsRequest = useMemo(
    () =>
      new QueryRequest({
        type: Deployment.type,
        scope: projectTypeId ? [projectTypeId] : [],
        name: 'DeskWelcomeSettings.deployments',
      }),
    [projectTypeId],
  );
  const { data: deployments = [] } = useEntitiesQuery<Deployment>(deploymentsRequest, { enabled: !!projectTypeId });
  if (!agent) return null;
  const placed = deployments.find((d) => d.main_agent_id === agent.typeId.toString());
  return (
    <>
      <div className={row} data-testid="help-desk-answers">
        <span className="w-32 shrink-0 text-muted-foreground">
          <Trans>Answers</Trans>
        </span>
        <span className="flex-1">
          {agent.reply_mode === AgentReplyMode.ALWAYS ? (
            <Trans>The agent · no approval</Trans>
          ) : (
            <Trans>The agent · a person approves its answers</Trans>
          )}
        </span>
      </div>
      <div className={row} data-testid="help-desk-support-agent">
        <span className="w-32 shrink-0 text-muted-foreground">
          <Trans>Support agent</Trans>
        </span>
        <span className="min-w-0 flex-1 truncate">{agent.name || agent.id}</span>
        {placed ? (
          <StatePill state={deploymentRowState(placed)} />
        ) : (
          <span className="text-xs text-muted-foreground">
            <Trans>Not deployed</Trans>
          </span>
        )}
        {project && (
          <Button size="sm" variant="outline" onClick={() => setDeployOpen(true)} data-testid="help-desk-deploy-agent">
            <Trans>Deploy</Trans>
          </Button>
        )}
      </div>
      {project && (
        <NewDeploymentDialog
          project={project}
          presetMainAgentId={agent.id}
          open={deployOpen}
          onOpenChange={setDeployOpen}
          onLaunched={() => setDeployOpen(false)}
        />
      )}
    </>
  );
}
