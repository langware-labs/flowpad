import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react';
import { Loader2 } from 'lucide-react';
import { Plural, Trans, useLingui } from '@lingui/react/macro';
import { type Agent, type AgentVersionState, type Project } from '@sdk';

import { Button } from '@src/components/ui/button';
import { StepList } from '@src/components/ui/step-list';
import { ProjectCloudLinkButton } from '@src/components/project-home/ProjectCloudLinkButton';
import { GitRequiredStrip } from '@src/components/git/GitRequiredStrip';
import { useCloudAuthed } from '@src/hooks/use-cloud-authed';
import { useCloudLoginGate } from '@src/hooks/use-cloud-login-gate';
import { isHubOnly } from '@src/navigation/hub-runtime';
import { notify } from '@src/notifications';
import type { Step, StepStatus } from '@src/hooks/use-step-flow';

import {
  DEPLOY_STEP_IDS,
  deployBlocker,
  deployReadiness,
  deployReadyState,
  type DeployStepId,
  type DeployStepState,
} from './deploy-readiness';

interface AgentDeployChecklistProps {
  /** The project being deployed — the whole repository goes. */
  project: Project;
  /** Its main agent, when it has one: its published version is the last row. */
  agent?: Agent | null;
  /**
   * Tri-state readiness for the host's Deploy button. `null` means "still
   * checking" and must NOT disable it — see `deployReadyState`.
   */
  onReadinessChange?: (ready: boolean | null) => void;
  /** What the deploy has to commit and push first, as it is read. */
  onPendingChange?: (pending: PendingWork | null) => void;
}

/** A git checkout's work the deploy commits and pushes as its first step. */
export interface PendingWork {
  uncommitted: number;
  unpushed: number;
  /** With no remote of its own the commit is the whole job. */
  hasRemote: boolean;
}

/** That work, or null when there is none (or the project is no git checkout). */
export function pendingWork(version: AgentVersionState | null): PendingWork | null {
  const { uncommitted = 0, unpushed = 0 } = version ?? {};
  if (!version?.git_native || uncommitted + unpushed === 0) return null;
  return { uncommitted, unpushed, hasRemote: version.has_remote === true };
}

const STEP_STATUS: Record<DeployStepState, StepStatus> = {
  done: 'success',
  checking: 'loading',
  todo: 'idle',
};

/**
 * What still has to happen before this agent can be deployed to the cloud.
 *
 * Asks the backend's deploy gates BEFORE the click and lists only the unmet ones,
 * the first with the button that fixes it: sign in to Flowpad cloud, then link the
 * project to the cloud. A deploy publishes the agent into its project's
 * hub-hosted repository, so there is nothing to publish by hand and no git
 * repository, remote, push or GitHub connection is needed on this computer.
 *
 * A project that is a git checkout deploys its commits, so the deploy commits and
 * pushes first; what it will commit is listed here, with nothing to press.
 *
 * Re-checks are EVENT-driven: the version is re-read when the agent changes.
 * No interval, no polling.
 */
export function AgentDeployChecklist({
  project,
  agent,
  onReadinessChange,
  onPendingChange,
}: AgentDeployChecklistProps) {
  const { t } = useLingui();
  const hubMode = isHubOnly();

  const cloudAuthed = useCloudAuthed();
  const requireCloudLogin = useCloudLoginGate();

  const [loginBusy, setLoginBusy] = useState(false);
  const [version, setVersion] = useState<AgentVersionState | null>(null);

  // No project, or one that no longer loads, is an answer: only a load under way is "still checking".
  const projectPublished = project.remote === true;

  const loadVersion = useCallback(async () => {
    if (hubMode || !agent) return;
    try {
      setVersion(await agent.versionState());
    } catch {
      // Unreadable is "unknown", never "nothing to commit": the deploy itself refuses what it may not commit.
      setVersion(null);
    }
  }, [agent, hubMode]);

  useEffect(() => {
    void loadVersion();
  }, [loadVersion, agent?.updated_date]);

  const states = useMemo(() => deployReadiness({ cloudAuthed, projectPublished }), [cloudAuthed, projectPublished]);

  const ready = deployReadyState(states);
  useEffect(() => {
    onReadinessChange?.(ready);
  }, [ready, onReadinessChange]);

  const pending = useMemo(() => pendingWork(version), [version]);
  useEffect(() => {
    onPendingChange?.(pending);
  }, [pending, onPendingChange]);

  const runLogin = useCallback(async () => {
    if (loginBusy) return;
    setLoginBusy(true);
    try {
      const login = await requireCloudLogin();
      if (!login.ok) {
        notify.error({ title: t`Could not sign in to the cloud`, message: login.error, forceToast: true });
      }
    } finally {
      setLoginBusy(false);
    }
  }, [loginBusy, requireCloudLogin, t]);

  const labels: Record<DeployStepId, string> = {
    'cloud-login': t`Signed in to Flowpad cloud`,
    project: t`Project linked to cloud`,
  };

  const blocker = deployBlocker(states);

  const actionButton = (label: string, testId: string, busy: boolean, run: () => void): ReactNode => (
    <Button size="sm" className="h-6 px-2 text-xs" disabled={busy} onClick={run} data-testid={testId}>
      {busy && <Loader2 className="me-1 h-3 w-3 animate-spin" />}
      {label}
    </Button>
  );

  const actionFor = (id: DeployStepId): ReactNode | undefined => {
    switch (id) {
      case 'cloud-login':
        return actionButton(t`Sign in`, 'agent-deploy-action-cloud-login', loginBusy, () => void runLogin());
      case 'project':
        // The whole Project remediation, reused rather than re-implemented. It
        // renders its own green "Linked to cloud" chip once the project is
        // linked — which is why it is mounted only while this row is the
        // blocker, so that chip never doubles up with the row's Done marker.
        return <ProjectCloudLinkButton project={project} />;
      default:
        return undefined;
    }
  };

  const unmet = DEPLOY_STEP_IDS.filter((id) => states[id] !== 'done');
  const steps: Step<DeployStepId>[] = unmet.map((id) => {
    const state = states[id];
    return {
      id,
      label: labels[id],
      status: STEP_STATUS[state],
      // Only the blocker is actionable: linking a project before signing in to
      // the cloud is a button that cannot work.
      action: id === blocker && state === 'todo' ? actionFor(id) : undefined,
    };
  });

  // The hub has no local project and no local credentials, so every row here
  // would be unanswerable there.
  if (hubMode) return null;

  return (
    <div className="mb-3">
      {steps.length > 0 && (
        <>
          <p className="mb-1.5 text-xs font-medium text-muted-foreground">
            <Trans>Before you can deploy</Trans>
          </p>
          <StepList steps={steps} testId="agent-deploy-checklist" testIdPrefix="agent-deploy" />
        </>
      )}
      {pending && (
        <div data-testid="agent-deploy-commits">
          <p className="mb-1.5 text-xs font-medium text-muted-foreground">
            <LaunchCommits pending={pending} listed />
          </p>
          {pending.uncommitted > 0 && (
            <div
              className="rounded-lg border border-border bg-card/50 px-4 py-3"
              data-testid="agent-deploy-commit-review"
            >
              <p className="mb-1 text-xs text-muted-foreground">
                <Trans>Everything below goes into the commit, not only the agent:</Trans>
              </p>
              <ul className="max-h-32 overflow-y-auto font-mono text-xs">
                {(version?.uncommitted_paths ?? []).map((path) => (
                  <li key={path} className="truncate" title={path}>
                    {path}
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}
      {version && (
        <p className="mt-2 text-xs text-muted-foreground" data-testid="agent-deploy-uploads">
          {version.git_native ? (
            <Trans>
              A deploy uploads this project's commits to Flowpad cloud — the whole repository, not only the agent.
            </Trans>
          ) : (
            <Trans>A deploy uploads this project to Flowpad cloud.</Trans>
          )}
        </p>
      )}
      {/* No git yet: neither its own checkout nor Flowpad git (the hub repo a linked project gets). */}
      {version?.git_native === false && !projectPublished && <GitRequiredStrip project={project} className="mt-2" />}
    </div>
  );
}

/** "Launch also commits and pushes your 2 changes." — beside Launch, and (`listed`) over the files it takes. */
export function LaunchCommits({ pending, listed = false }: { pending: PendingWork; listed?: boolean }) {
  const { uncommitted, unpushed, hasRemote } = pending;
  if (uncommitted === 0)
    return listed ? (
      <Plural value={unpushed} one="Launch pushes this 1 commit" other="Launch pushes these # commits" />
    ) : (
      <Plural value={unpushed} one="Launch also pushes your 1 commit." other="Launch also pushes your # commits." />
    );
  if (!hasRemote)
    return listed ? (
      <Plural value={uncommitted} one="Launch commits this 1 change" other="Launch commits these # changes" />
    ) : (
      <Plural
        value={uncommitted}
        one="Launch also commits your 1 change."
        other="Launch also commits your # changes."
      />
    );
  return listed ? (
    <Plural
      value={uncommitted}
      one="Launch commits and pushes this 1 change"
      other="Launch commits and pushes these # changes"
    />
  ) : (
    <Plural
      value={uncommitted}
      one="Launch also commits and pushes your 1 change."
      other="Launch also commits and pushes your # changes."
    />
  );
}
