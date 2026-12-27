/**
 * Where the agent was published: a card per deployment it is the main agent of, each opening that deployment's page in
 * its PROJECT. It is shared from here, and what a card can do besides (resume, update) is on it too.
 */
import { AgentMode, dataContext, Project, type Agent, type Deployment } from '@sdk';
import { isTerminal } from '@sdk/activity';
import { Trans, useLingui } from '@lingui/react/macro';
import { Loader2, Server } from 'lucide-react';
import { useEffect, useState } from 'react';

import { useAgentChannels } from '@src/components/agent-resources/AgentWebhooksSection';
import { ItemCard } from '@src/components/items/ItemCard';
import { deploymentRowState } from '@src/components/items/item-state';
import { canDo } from '@src/components/items/role';
import { deploymentCard } from '@src/components/project-deployments/deployment-card';
import {
  UpdateState,
  useCommitsNotice,
  useUpdateInOnePress,
} from '@src/components/project-deployments/use-deployment-update';
import { Dialog, DialogContent, DialogTitle } from '@src/components/ui/dialog';
import { errorMessage } from '@src/lib/error-message';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { notify } from '@src/notifications';
import { useActivitySpec } from '@src/store/activity-store';

import { AgentAutoLaunchTab } from './AgentAutoLaunchTab';
import { AgentViewers } from './AgentViewers';
import { ShareDeploymentDialog } from './ShareDeploymentDialog';
import { SharePeopleDialog } from './SharePeopleDialog';
import { isPublicPlace, useAgentPlaces } from './use-agent-places';

export function AgentPublished({
  agent,
  onPublish,
}: {
  agent: Agent;
  /** Publish it; absent where it is only looked at (the graph's details panel). */
  onPublish?: () => void;
}) {
  const { t } = useLingui();
  const { places, settled, reload: onChanged } = useAgentPlaces(agent);
  const failed = settled && !places;
  const [sharing, setSharing] = useState<Deployment | null>(null);
  // This computer is the project's own switch, and what people opened by a link or a code is inside what was shared.
  const published = (places ?? []).filter((p) => !p.is_local && !isPublicPlace(p.deployment)).map((p) => p.deployment);
  // An admin may see that it runs somewhere without being let into the deployment itself.
  const wired = useAgentChannels(dataContext.caps.localFiles ? null : agent);
  // A publish still on its way, its dialog closed or lost to a refresh (the page watches the project it reports on).
  const deploy = useActivitySpec('deploy', agent.project_id ? `${Project.type}-${agent.project_id}` : null);
  const publishing = !!onPublish && !!deploy && !isTerminal(deploy);
  const unlisted = published.length === 0 ? (wired?.deployments ?? []).filter((d) => !isPublicPlace(d)) : [];

  return (
    <section aria-label={t`Published`} data-testid="agent-published">
      <h3 className="mb-2 text-sm font-semibold">
        <Trans>Published</Trans>
      </h3>
      {failed ? (
        <p className="text-sm text-destructive" role="alert" data-testid="agent-published-error">
          <Trans>Could not read where this agent is published.</Trans>{' '}
          <button
            type="button"
            className="text-primary underline-offset-2 hover:underline"
            onClick={() => void onChanged()}
          >
            <Trans>Try again</Trans>
          </button>
        </p>
      ) : places === null ? (
        <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />
      ) : published.length + unlisted.length === 0 && publishing ? (
        <p className="flex items-center gap-2 text-sm text-muted-foreground" data-testid="agent-publishing">
          <Loader2 className="h-4 w-4 animate-spin" />
          <Trans>Publishing…</Trans>
        </p>
      ) : published.length + unlisted.length === 0 ? (
        <p className="text-sm text-muted-foreground" data-testid="agent-published-empty">
          <Trans>Not published yet.</Trans>{' '}
          {onPublish && (
            <button
              type="button"
              className="text-primary underline-offset-2 hover:underline"
              onClick={onPublish}
              data-testid="agent-published-create"
            >
              <Trans>Publish it</Trans>
            </button>
          )}
        </p>
      ) : (
        <div className="grid grid-cols-1 gap-3 md:grid-cols-2 xl:grid-cols-3" data-testid="agent-published-list">
          {published.map((deployment) => (
            <PublishedCard
              key={deployment.id}
              deployment={deployment}
              onShare={() => setSharing(deployment)}
              onChanged={onChanged}
            />
          ))}
          {unlisted.map((d) => (
            <div
              key={d.typeid}
              className="flex items-center gap-2 rounded-xl border bg-card p-4 text-sm shadow-sm"
              data-testid={`agent-hub-deployment-${d.typeid}`}
            >
              <Server className="size-4 shrink-0 text-muted-foreground" />
              {d.node_typeid ? <Trans>Cloud machine</Trans> : <Trans>No machine yet</Trans>}
            </div>
          ))}
        </div>
      )}
      <SharedBefore agent={agent} />
      <AgentViewers agent={agent} />
      {sharing &&
        (sharing.agent_mode === AgentMode.Private ? (
          <ShareDeploymentDialog agent={agent} deployment={sharing} onClose={() => setSharing(null)} />
        ) : (
          <SharePeopleDialog deployment={sharing} onClose={() => setSharing(null)} />
        ))}
    </section>
  );
}

/** Codes and a link given out with no private deployment behind them keep working: here they are managed. */
function SharedBefore({ agent }: { agent: Agent }) {
  const [shared, setShared] = useState(false);
  const [open, setOpen] = useState(false);
  // Read again when the dialog closes: sharing may have been turned off in it.
  useEffect(() => {
    if (open) return;
    let live = true;
    agent
      .publicDeployments()
      .then(({ settings }) => live && setShared(!!settings?.allow_visitor_deployment && !settings.deployment_id))
      .catch(() => {});
    return () => {
      live = false;
    };
  }, [agent, open]);
  if (!shared) return null;
  return (
    <p className="mt-3 text-sm text-muted-foreground" data-testid="agent-shared-before">
      <Trans>People can open their own copy of this agent.</Trans>{' '}
      <button
        type="button"
        className="text-primary underline-offset-2 hover:underline"
        onClick={() => setOpen(true)}
        data-testid="agent-shared-manage"
      >
        <Trans>Manage sharing</Trans>
      </button>
      <Dialog open={open} onOpenChange={setOpen}>
        <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-4xl">
          <DialogTitle className="sr-only">
            <Trans>Sharing</Trans>
          </DialogTitle>
          <AgentAutoLaunchTab agent={agent} />
        </DialogContent>
      </Dialog>
    </p>
  );
}

function PublishedCard({
  deployment,
  onShare,
  onChanged,
}: {
  deployment: Deployment;
  onShare: () => void;
  onChanged: () => void | Promise<void>;
}) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const [resuming, setResuming] = useState(false);
  const version = useUpdateInOnePress(deployment);
  const commits = useCommitsNotice(deployment);
  const paused = deploymentRowState(deployment) === 'paused';
  const resume = async () => {
    setResuming(true);
    try {
      await deployment.resume();
      await onChanged();
    } catch (e) {
      const failure = t`Could not resume the deployment`;
      notify.error({ title: failure, message: errorMessage(e, failure), forceToast: true });
    } finally {
      setResuming(false);
    }
  };
  const page = deployment.projectPagePointer ?? deployment.dockPointer;
  return (
    <ItemCard
      onOpen={() => navigation.openDock(page)}
      card={{
        ...deploymentCard(deployment),
        actions: [
          { key: 'resume', label: t`Resume`, onSelect: () => void resume(), allowed: paused, disabled: resuming },
          {
            key: 'update',
            label: version.state === UpdateState.Running ? t`Updating…` : t`Update`,
            title: commits,
            onSelect: () => void version.press(),
            allowed: !paused && version.state !== UpdateState.Current,
            disabled: version.state === UpdateState.Running,
          },
          {
            key: 'share',
            label: t`Share`,
            onSelect: onShare,
            // A shared one is given to people by name, which is its owner's to do.
            allowed: deployment.agent_mode === AgentMode.Private || canDo(deployment, 'members') !== false,
            primary: true,
          },
        ],
      }}
    />
  );
}
