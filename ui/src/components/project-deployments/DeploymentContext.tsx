import { Trans, useLingui } from '@lingui/react/macro';
import { useQuery } from '@tanstack/react-query';
import type { Agent, Deployment, Project } from '@sdk';
import { useEntity } from '@sdk/react/hooks';

import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';

/**
 * "commit 1a2b3c4d · version 3", "tag v1.2 · 1a2b3c4d" — what a deployment follows, and the commit and version
 * actually on the box. The commit too: each machine counts its own versions.
 */
export function useSourceLabel(): (deployment: Deployment) => string {
  const { t } = useLingui();
  return (deployment) => {
    const kind =
      deployment.source_kind === 'tag' ? t`tag` : deployment.source_kind === 'release' ? t`release` : t`commit`;
    const ref = deployment.source_kind === 'commit' ? deployment.source_ref?.slice(0, 8) : deployment.source_ref;
    const running = deployment.source_revision?.slice(0, 8);
    const number = deployment.source_version;
    return [ref ? `${kind} ${ref}` : kind, running && running !== ref ? running : null, number && t`version ${number}`]
      .filter(Boolean)
      .join(' · ');
  };
}

/** The conversation that tells how this deployment's upgrades went; null when the viewer started none. */
function useUpgradeConversation(deployment: Deployment, agent: Agent | null): string | null {
  const { data } = useQuery({
    queryKey: ['deployment-upgrades', deployment.id, deployment.source_version, deployment.pending_upgrade?.send_id],
    queryFn: async () => {
      const operations = (await agent?.itOperations()) ?? [];
      return operations.find((o) => o.op_id === `upgrade-${deployment.id}`)?.conversation_id ?? null;
    },
    enabled: !!agent && !deployment.isLocal,
    retry: false,
  });
  return data ?? null;
}

/** The source line on a deployment's page: what it follows, what runs, and the way to its upgrades' conversation. */
export function DeploymentSource({ deployment, agent }: { deployment: Deployment; agent: Agent | null }) {
  const { navigation } = useDockNavigation();
  const label = useSourceLabel()(deployment);
  const upgrades = useUpgradeConversation(deployment, agent);
  return (
    <p className="py-2 text-xs text-muted-foreground" data-testid="deployment-source">
      <Trans>Source</Trans>: <span className="font-mono">{label}</span>
      {upgrades && (
        <button
          type="button"
          className="ms-2 underline underline-offset-2 hover:text-foreground"
          onClick={() => navigation.openDock(DockPointer.forConversation(upgrades))}
          data-testid="deployment-upgrades-link"
        >
          <Trans>Upgrade history</Trans>
        </button>
      )}
    </p>
  );
}

/** What the deployment maps on its machine — each declared service (a web app's routes, the agent's chat). */
export function DeploymentResources({ deployment }: { deployment: Deployment }) {
  if (!deployment.exposes.length) return null;
  return (
    <ul className="flex flex-wrap gap-1.5 pb-2" data-testid="deployment-resources">
      {deployment.exposes.map((declared) => (
        <li
          key={declared.name}
          className="rounded-full border px-2 py-0.5 font-mono text-[11px] text-muted-foreground"
          data-testid={`deployment-resource-${declared.name}`}
        >
          {declared.name} · {declared.subkind} · {declared.protocol.spec_kind}
        </li>
      ))}
    </ul>
  );
}

/** One line of a deployment's whole context, for a row anywhere: project · main agent · source · apps. */
export function DeploymentContextLine({ deployment }: { deployment: Deployment }) {
  const { t } = useLingui();
  const { data: project } = useEntity<Project>(deployment.projectTypeId);
  const { data: agent } = useEntity<Agent>(deployment.mainAgentTypeId);
  const source = useSourceLabel()(deployment);
  const apps = deployment.exposes.map((e) => e.name).join(', ');
  return (
    <span className="truncate text-xs text-muted-foreground" data-testid={`deployment-context-${deployment.id}`}>
      {[project?.name, agent?.name ?? t`No agent`, source, apps || null].filter(Boolean).join(' · ')}
    </span>
  );
}
