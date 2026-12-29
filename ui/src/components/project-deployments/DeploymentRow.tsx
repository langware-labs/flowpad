/**
 * A deployment as one row, the same in an agent's Deployments and in its project's: what it is, its state, one
 * quiet line about it, its one control and the way into its page.
 */
import { Agent, Deployment, type Project } from '@sdk';
import { Trans, useLingui } from '@lingui/react/macro';
import { ChevronRight, Laptop, type LucideIcon } from 'lucide-react';
import { type ReactNode, useState } from 'react';

import { channelLabel } from '@src/components/conversation/channel-attribution';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { ItemChip, StatePill } from '@src/components/items/ItemCard';
import { deploymentRowState } from '@src/components/items/item-state';
import { Button } from '@src/components/ui/button';
import { Popover, PopoverAnchor, PopoverContent } from '@src/components/ui/popover';
import { Switch } from '@src/components/ui/switch';
import { errorMessage } from '@src/lib/error-message';
import { notify } from '@src/notifications';

import { deploymentMode } from './deployment-card';
import { UpdateState, useCommitsNotice, useUpdateInOnePress } from './use-deployment-update';

/** "Email, Slack": the channels people reach it on, or an empty string. */
export function channelsLine(deployment: Pick<Deployment, 'channels'>): string {
  return deployment.channels.map(channelLabel).join(', ');
}

export function RowShell({
  Icon,
  name,
  state,
  sub,
  control,
  onOpen,
  testId,
}: {
  Icon: LucideIcon;
  name: ReactNode;
  state?: ReactNode;
  sub?: ReactNode;
  control?: ReactNode;
  /** Absent: there is no page to open (it runs nowhere yet). */
  onOpen?: () => void;
  testId: string;
}) {
  return (
    <li className="flex items-center">
      <button
        type="button"
        disabled={!onOpen}
        onClick={onOpen}
        className="flex min-w-0 flex-1 items-center gap-3 px-3 py-3 text-start enabled:hover:bg-muted/60"
        data-testid={testId}
      >
        <Icon className="h-4 w-4 shrink-0 text-muted-foreground" />
        <span className="min-w-0 flex-1">
          <span className="flex items-center gap-2 text-sm font-medium">
            <span className="truncate">{name}</span>
            {state}
          </span>
          {sub && <span className="block truncate text-xs text-muted-foreground">{sub}</span>}
        </span>
      </button>
      <span className="flex shrink-0 items-center gap-1 pe-3">
        {control}
        {onOpen && <ChevronRight className="h-4 w-4 text-muted-foreground rtl:-scale-x-100" aria-hidden />}
      </span>
    </li>
  );
}

/** One cloud deployment. `context` says what the list around it does not (its agent, on a project's page). */
export function CloudDeploymentRow({
  deployment,
  context,
  onOpen,
  onChanged,
}: {
  deployment: Deployment;
  context?: (string | null)[];
  onOpen?: () => void;
  onChanged: () => void | Promise<void>;
}) {
  const { t } = useLingui();
  const [busy, setBusy] = useState(false);
  const state = deploymentRowState(deployment);
  const version = useUpdateInOnePress(deployment);
  const commits = useCommitsNotice(deployment);
  const mode = deploymentMode(deployment);
  const resume = async () => {
    setBusy(true);
    try {
      await deployment.resume();
      await onChanged();
    } catch (e) {
      const failure = t`Could not resume the deployment`;
      notify.error({ title: failure, message: errorMessage(e, failure), forceToast: true });
    } finally {
      setBusy(false);
    }
  };
  return (
    <RowShell
      Icon={iconForType(Deployment.type)}
      name={deployment.name}
      state={
        <>
          <StatePill state={state} />
          {mode && <ItemChip>{mode}</ItemChip>}
        </>
      }
      sub={[
        ...(context ?? []),
        channelsLine(deployment),
        state !== 'paused' &&
          version.state === UpdateState.Behind &&
          commits &&
          t`Update also commits and pushes your changes`,
      ]
        .filter(Boolean)
        .join(' · ')}
      control={
        state === 'paused' ? (
          <Button
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() => void resume()}
            data-testid={`project-deployment-resume-${deployment.id}`}
          >
            <Trans>Resume</Trans>
          </Button>
        ) : (
          version.state !== UpdateState.Current && (
            <Button
              size="sm"
              variant="outline"
              disabled={version.state === UpdateState.Running}
              title={commits}
              onClick={() => void version.press()}
              data-testid={`project-deployment-update-${deployment.id}`}
            >
              {version.state === UpdateState.Running ? <Trans>Updating…</Trans> : <Trans>Update</Trans>}
            </Button>
          )
        )
      }
      onOpen={onOpen}
      testId={`project-deployment-row-${deployment.id}`}
    />
  );
}

/**
 * This computer: always listed, with the switch that runs one of the project's agents here (on deploys it, off
 * deletes it). On = an agent is placed here: a row without one (a web app opened here makes it) answers nobody.
 */
export function LocalDeploymentRow({
  project,
  local,
  agents,
  mainAgentId,
  context,
  onOpen,
  onChanged,
}: {
  project: Project;
  local: Deployment | null;
  /** The project's agents; `undefined` until they are read. */
  agents?: Agent[];
  /** The agent a first run answers with; absent = the project's recommendation, its only agent, or asked. */
  mainAgentId?: string | null;
  context?: (string | null)[];
  onOpen?: () => void;
  onChanged: () => void | Promise<void>;
}) {
  const { t } = useLingui();
  const [busy, setBusy] = useState(false);
  const [choosing, setChoosing] = useState(false);
  const on = !!local?.mainAgentId;
  const noAgent = !on && !mainAgentId && agents?.length === 0;
  const enabled = agents?.filter((a) => a.enabled) ?? [];
  // None enabled: the deploy itself refuses, naming the disabled agent.
  const choices = enabled.length ? enabled : (agents ?? []);

  const change = async (run: () => Promise<unknown>) => {
    setBusy(true);
    try {
      await run();
      await onChanged();
    } catch (e) {
      const failure = t`Could not change where the project runs`;
      notify.error({ title: failure, message: errorMessage(e, failure), forceToast: true });
    } finally {
      setBusy(false);
    }
  };
  const runHere = (agentId: string) => project.deploy({ provider: 'local', mainAgentId: `${Agent.type}-${agentId}` });
  const turnOn = async () => {
    if (mainAgentId) return runHere(mainAgentId);
    if (choices.length === 1) return runHere(choices[0].id);
    const { main_agent_id: recommended } = await project.deployDefaults();
    const main = choices.find((a) => `${Agent.type}-${a.id}` === recommended);
    if (main) return runHere(main.id);
    setChoosing(true);
  };

  return (
    <RowShell
      Icon={Laptop}
      name={t`This computer`}
      state={local && on && <StatePill state={deploymentRowState(local)} />}
      sub={
        noAgent
          ? t`This project has no agents.`
          : [...((on && context) || []), t`Free, answers while this computer is awake`].filter(Boolean).join(' · ')
      }
      control={
        <Popover open={choosing} onOpenChange={setChoosing}>
          <PopoverAnchor asChild>
            <span className="flex">
              <Switch
                checked={on}
                disabled={busy || (!on && !mainAgentId && !agents?.length)}
                onCheckedChange={(next) => void change(next ? turnOn : async () => local?.delete())}
                aria-label={t`Run on this computer`}
                title={noAgent ? t`This project has no agents.` : t`Run on this computer`}
                data-testid="project-local-toggle-switch"
              />
            </span>
          </PopoverAnchor>
          <PopoverContent align="end" className="w-56 p-1" data-testid="project-local-choose-agent">
            <p className="px-2 py-1.5 text-xs text-muted-foreground">
              <Trans>Which agent runs here?</Trans>
            </p>
            {choices.map((a) => (
              <Button
                key={a.id}
                variant="ghost"
                size="sm"
                className="w-full justify-start"
                onClick={() => {
                  setChoosing(false);
                  void change(() => runHere(a.id));
                }}
                data-testid={`project-local-agent-${a.id}`}
              >
                <span className="truncate">{a.displayName}</span>
              </Button>
            ))}
          </PopoverContent>
        </Popover>
      }
      onOpen={local ? onOpen : undefined}
      testId={local ? `project-deployment-row-${local.id}` : 'project-deployment-row-local'}
    />
  );
}
