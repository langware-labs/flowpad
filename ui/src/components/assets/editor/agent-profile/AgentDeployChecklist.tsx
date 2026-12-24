import { useCallback, useEffect, useMemo, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { Plural, Trans, useLingui } from '@lingui/react/macro';
import { type Agent, type AgentVersionState } from '@sdk';

import { Button } from '@src/components/ui/button';
import { StepList } from '@src/components/ui/step-list';
import { useCloudAuthed } from '@src/hooks/use-cloud-authed';
import { useCloudLoginGate } from '@src/hooks/use-cloud-login-gate';
import { isHubOnly } from '@src/navigation/hub-runtime';
import { notify } from '@src/notifications';

interface AgentDeployChecklistProps {
  /** Its main agent, when it has one: its published version is the last row. */
  agent?: Agent | null;
  /** Whether Publish may go: only a missing cloud sign-in holds it back. */
  onReadinessChange?: (ready: boolean) => void;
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

/**
 * What still has to happen before this agent can be deployed to the cloud.
 *
 * Only a cloud sign-in does, with the button that fixes it. The deploy links the project to the cloud and publishes
 * the agent into its hub-hosted repository itself, so there is nothing to publish by hand and no git repository,
 * remote, push or GitHub connection is needed on this computer.
 *
 * A project that is a git checkout deploys its commits, so the deploy commits and
 * pushes first; what it will commit is listed here, with nothing to press.
 *
 * Re-checks are EVENT-driven: the version is re-read when the agent changes.
 * No interval, no polling.
 */
export function AgentDeployChecklist({ agent, onReadinessChange, onPendingChange }: AgentDeployChecklistProps) {
  const { t } = useLingui();
  const hubMode = isHubOnly();

  const cloudAuthed = useCloudAuthed();
  const requireCloudLogin = useCloudLoginGate();

  const [loginBusy, setLoginBusy] = useState(false);
  const [version, setVersion] = useState<AgentVersionState | null>(null);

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

  useEffect(() => {
    onReadinessChange?.(cloudAuthed);
  }, [cloudAuthed, onReadinessChange]);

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

  // The hub has no local project and no local credentials, so every row here
  // would be unanswerable there.
  if (hubMode) return null;

  return (
    <div className="mb-3">
      {!cloudAuthed && (
        <>
          <p className="mb-1.5 text-xs font-medium text-muted-foreground">
            <Trans>Before you can publish</Trans>
          </p>
          <StepList
            steps={[
              {
                id: 'cloud-login',
                label: t`Signed in to Flowpad cloud`,
                status: 'idle',
                action: (
                  <Button
                    size="sm"
                    className="h-6 px-2 text-xs"
                    disabled={loginBusy}
                    onClick={() => void runLogin()}
                    data-testid="agent-deploy-action-cloud-login"
                  >
                    {loginBusy && <Loader2 className="me-1 h-3 w-3 animate-spin" />}
                    <Trans>Sign in</Trans>
                  </Button>
                ),
              },
            ]}
            testId="agent-deploy-checklist"
            testIdPrefix="agent-deploy"
          />
        </>
      )}
      {pending && (
        <div data-testid="agent-deploy-commits">
          <p className="mb-1.5 text-xs font-medium text-muted-foreground">
            <LaunchCommits pending={pending} />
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
                {pending.uncommitted > (version?.uncommitted_paths?.length ?? 0) && (
                  <li className="text-muted-foreground" data-testid="agent-deploy-commit-more">
                    <Plural
                      value={pending.uncommitted - (version?.uncommitted_paths?.length ?? 0)}
                      one="and # more"
                      other="and # more"
                    />
                  </li>
                )}
              </ul>
            </div>
          )}
        </div>
      )}
      {version && (
        <p className="mt-2 text-xs text-muted-foreground" data-testid="agent-deploy-uploads">
          {version.git_native ? (
            <Trans>
              Publishing uploads this project's commits to Flowpad cloud — the whole repository, not only the agent.
            </Trans>
          ) : (
            <Trans>Publishing uploads this project to Flowpad cloud.</Trans>
          )}
        </p>
      )}
    </div>
  );
}

/** "Publish commits and pushes these 2 changes", over the files it takes. */
function LaunchCommits({ pending }: { pending: PendingWork }) {
  const { uncommitted, unpushed, hasRemote } = pending;
  if (uncommitted === 0)
    return <Plural value={unpushed} one="Publishing pushes this 1 commit" other="Publishing pushes these # commits" />;
  if (!hasRemote)
    return (
      <Plural value={uncommitted} one="Publishing commits this 1 change" other="Publishing commits these # changes" />
    );
  return (
    <Plural
      value={uncommitted}
      one="Publishing commits and pushes this 1 change"
      other="Publishing commits and pushes these # changes"
    />
  );
}

/**
 * Beside Publish, in one sentence: what it does besides publishing, and nothing it will not do. `links`: the project
 * is not on Flowpad cloud yet. Whole sentences, never joined parts: a translation orders them its own way.
 */
export function LaunchAlso({ pending, links }: { pending: PendingWork | null; links: boolean }) {
  if (!pending) return links ? <Trans>Publishing also links this project to Flowpad cloud.</Trans> : null;
  const { uncommitted, unpushed, hasRemote } = pending;
  if (uncommitted === 0)
    return links ? (
      <Plural
        value={unpushed}
        one="Publishing also pushes your 1 commit and links this project to Flowpad cloud."
        other="Publishing also pushes your # commits and links this project to Flowpad cloud."
      />
    ) : (
      <Plural
        value={unpushed}
        one="Publishing also pushes your 1 commit."
        other="Publishing also pushes your # commits."
      />
    );
  if (!hasRemote)
    return links ? (
      <Plural
        value={uncommitted}
        one="Publishing also commits your 1 change and links this project to Flowpad cloud."
        other="Publishing also commits your # changes and links this project to Flowpad cloud."
      />
    ) : (
      <Plural
        value={uncommitted}
        one="Publishing also commits your 1 change."
        other="Publishing also commits your # changes."
      />
    );
  return links ? (
    <Plural
      value={uncommitted}
      one="Publishing also commits and pushes your 1 change, and links this project to Flowpad cloud."
      other="Publishing also commits and pushes your # changes, and links this project to Flowpad cloud."
    />
  ) : (
    <Plural
      value={uncommitted}
      one="Publishing also commits and pushes your 1 change."
      other="Publishing also commits and pushes your # changes."
    />
  );
}
