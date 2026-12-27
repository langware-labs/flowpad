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

/** This computer: always listed, with the switch that runs the project here (on deploys it, off deletes it). */
export function LocalDeploymentRow({
  deploy,
  local,
  mainAgentId,
  context,
  onOpen,
  onChanged,
}: {
  /** `Project.deploy` of the project this runs. */
  deploy: Project['deploy'];
  local: Deployment | null;
  /** The agent a first run answers with; absent = the project's own choice. */
  mainAgentId?: string | null;
  context?: (string | null)[];
  onOpen?: () => void;
  onChanged: () => void | Promise<void>;
}) {
  const { t } = useLingui();
  const [busy, setBusy] = useState(false);
  const toggle = async (next: boolean) => {
    setBusy(true);
    try {
      if (next)
        await deploy({
          provider: 'local',
          ...(mainAgentId ? { mainAgentId: `${Agent.type}-${mainAgentId}` } : {}),
        });
      else await local?.delete();
      await onChanged();
    } catch (e) {
      const failure = t`Could not change where the project runs`;
      notify.error({ title: failure, message: errorMessage(e, failure), forceToast: true });
    } finally {
      setBusy(false);
    }
  };
  return (
    <RowShell
      Icon={Laptop}
      name={t`This computer`}
      state={local && <StatePill state={deploymentRowState(local)} />}
      sub={[...(context ?? []), t`Free, answers while this computer is awake`].filter(Boolean).join(' · ')}
      control={
        <Switch
          checked={!!local}
          disabled={busy}
          onCheckedChange={(next) => void toggle(next)}
          aria-label={t`Run on this computer`}
          title={t`Run on this computer`}
          data-testid="project-local-toggle-switch"
        />
      }
      onOpen={local ? onOpen : undefined}
      testId={local ? `project-deployment-row-${local.id}` : 'project-deployment-row-local'}
    />
  );
}
