import { ScreenLoading } from '@src/components/ui/screen-loading';
import { lazy, Suspense, useEffect, useMemo, useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { ChevronLeft, Rocket } from 'lucide-react';
import { Agent, Deployment, QueryRequest, type Project } from '@sdk';
import { usePrimaryContentPending } from '@sdk/react/primary-content';
import { isHubOnly } from '@sdk/utils/hub-runtime';

import { Button } from '@src/components/ui/button';
import { NewDeploymentDialog } from '@src/components/assets/editor/agent-profile/NewDeploymentDialog';
import { useEntitiesQuery } from '@src/hooks/entity-hooks';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';

import { CloudDeploymentRow, LocalDeploymentRow } from './DeploymentRow';
import { useDeskSources } from '@src/components/helpdesk/desk-sources';
import { PROJECT_DEPLOY_MAIN_AGENT_OPTION, PROJECT_DEPLOYMENT_OPTION } from './project-deployments-url';
import { useDeployProgress } from './use-deploy-progress';

export { useDeployProgress };

const ProjectDeploymentPage = lazy(() =>
  import('./ProjectDeploymentPage').then((m) => ({ default: m.ProjectDeploymentPage })),
);

/**
 * The project's deployments (`/dock/project/<id>/project-deployments`): every placement of the project — this
 * computer with its switch, then each cloud machine with its main agent and channels — and Deploy.
 * `?deployment=<id>` opens one deployment's page; `?deploy_main_agent=<agentId>` opens New deployment with that
 * agent preset as main (an agent page's "Deploy"). Both are the URL's: a click only navigates.
 */
export function ProjectDeploymentsPage({ project }: { project: Project }) {
  const { t } = useLingui();
  const { navigation, currentDock } = useDockNavigation();
  const hub = isHubOnly();
  const options = currentDock?.options ?? {};
  const selectedId = options[PROJECT_DEPLOYMENT_OPTION] ?? null;
  const presetMainAgent = options[PROJECT_DEPLOY_MAIN_AGENT_OPTION] ?? null;
  // Closing the cloud NewDeploymentDialog removes `deploy_main_agent` from the URL so it does not
  // reopen, but the user may have dismissed it to toggle "Run on this computer" behind it — keep
  // the preset main agent for this project so the local switch still deploys that agent as main.
  const [presetForProject, setPresetForProject] = useState<{ projectId: string; agentId: string } | null>(() =>
    presetMainAgent ? { projectId: String(project.id), agentId: presetMainAgent } : null,
  );
  useEffect(() => {
    if (presetMainAgent) setPresetForProject({ projectId: String(project.id), agentId: presetMainAgent });
  }, [project.id, presetMainAgent]);
  const localMainAgent =
    presetMainAgent ?? (presetForProject?.projectId === String(project.id) ? presetForProject.agentId : null);
  const [newOpen, setNewOpen] = useState(false);
  const dialogOpen = newOpen || !!presetMainAgent;

  const deploymentsRequest = useMemo(
    () => new QueryRequest({ type: Deployment.type, scope: [project.typeId], name: 'ProjectDeploymentsPage' }),
    [project.typeId],
  );
  const { data: rows = [], isLoading, refetch } = useEntitiesQuery<Deployment>(deploymentsRequest);
  usePrimaryContentPending(isLoading);
  // A project's placements only — this computer's own row and a hub micro app are someone else's.
  const deployments = useMemo(() => rows.filter((d) => d.projectTypeId?.id === project.id), [rows, project.id]);
  const local = deployments.find((d) => d.isLocal) ?? null;
  const cloud = deployments.filter((d) => !d.isLocal);

  const agentsRequest = useMemo(
    () => new QueryRequest({ type: Agent.type, scope: [project.typeId], name: 'ProjectDeploymentsPage.agents' }),
    [project.typeId],
  );
  const { data: agents } = useEntitiesQuery<Agent>(agentsRequest);
  const agentName = (d: Deployment) => agents?.find((a) => a.id === d.mainAgentId)?.displayName ?? null;
  // A deployment whose agent owns a help-desk channel names that desk.
  const deskSources = useDeskSources(!hub);

  /** Which agent answers there, and the desk it keeps. */
  const contextOf = (d: Deployment) => [
    agentName(d) ?? t`No agent`,
    ...deskSources.filter((s) => d.main_agent_id && s.owner === d.main_agent_id).map((s) => `🛟 ${s.name}`),
  ];

  useDeployProgress(project, refetch);

  const go = (opts: { deploymentId?: string | null; mainAgentId?: string | null } = {}) =>
    navigation.openDockOnThisPage(DockPointer.forProjectDeployments(String(project.id), opts));

  const closeDialog = (open: boolean) => {
    if (open) return;
    setNewOpen(false);
    if (presetMainAgent && currentDock)
      navigation.openDock(currentDock.withOption(PROJECT_DEPLOY_MAIN_AGENT_OPTION, null));
  };

  if (selectedId) {
    return (
      <div className="flex h-full min-h-0 flex-col" data-testid="project-deployments-selected">
        <Button
          variant="ghost"
          size="sm"
          className="mb-2 self-start"
          onClick={() => go()}
          data-testid="project-deployments-back"
        >
          <ChevronLeft className="me-1 h-4 w-4" />
          <Trans>Published</Trans>
        </Button>
        <Suspense fallback={<ScreenLoading />}>
          <ProjectDeploymentPage project={project} deploymentId={selectedId} />
        </Suspense>
      </div>
    );
  }

  return (
    <section className="flex flex-col gap-4" data-testid="project-deployments">
      <div className="flex items-center justify-between gap-2">
        <h1 className="text-lg font-semibold">
          <Trans>Published</Trans>
        </h1>
        <Button size="sm" onClick={() => setNewOpen(true)} data-testid="project-new-deployment">
          <Rocket className="h-3.5 w-3.5" />
          <Trans>Publish</Trans>
        </Button>
      </div>

      {isLoading ? null : hub && deployments.length === 0 ? (
        <p className="text-xs text-muted-foreground" data-testid="project-deployments-empty">
          <Trans>Not published yet. Publish it to give this project a machine of its own.</Trans>
        </p>
      ) : (
        <ul className="flex flex-col divide-y rounded-md border" data-testid="project-deployments-list">
          {!hub && (
            <LocalDeploymentRow
              project={project}
              local={local}
              agents={agents}
              mainAgentId={localMainAgent}
              context={local ? contextOf(local) : undefined}
              onOpen={() => local && go({ deploymentId: local.id })}
              onChanged={refetch}
            />
          )}
          {cloud.map((d) => (
            <CloudDeploymentRow
              key={d.id}
              deployment={d}
              context={contextOf(d)}
              onOpen={() => go({ deploymentId: d.id })}
              onChanged={refetch}
            />
          ))}
        </ul>
      )}

      {dialogOpen && (
        <NewDeploymentDialog
          project={project}
          presetMainAgentId={presetMainAgent}
          open
          onOpenChange={closeDialog}
          onLaunched={(id) => (id ? go({ deploymentId: id }) : undefined)}
        />
      )}
    </section>
  );
}
