import { rememberLaunch } from '@src/components/terminal/openers/last-launch';
import { ViewMode } from '@src/contexts/view-mode-context';
import { useAgentContext } from '@src/contexts/agent-context';
import { useDefaultWorkerType } from '@src/contexts/HarnessCapabilitiesContext';
import { startAgentSession } from '@src/components/agents/use-agent-launcher';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { notify } from '@src/notifications/notify';
import { Agent, type AgenticProcess, TypeId } from '@sdk';
import { useCallback } from 'react';
import { useLingui } from '@lingui/react/macro';
import { createVibeProcessForProject } from './use-start-vibe-session';

/**
 * Vibe's New — a new build, started from the session bar over the workspace's pane.
 *
 * It EAGERLY creates the fresh AgenticProcess and rebinds the workspace URL. Vibe
 * is bound to its process by the dock URL (useVibeWorkspaceSession), and a sibling
 * surface (Terminal view mode) reads that SAME URL; a New that only cleared the
 * composer would leave a user who switches to Terminal before typing in the old,
 * already-used session (FLOWPAD-2027). The chat resets once the new process lands,
 * through `initialProcessId` changing underneath, same as picking from history.
 *
 * `pending` is the host's: it is held until the process is created AND the URL
 * rebound, and the host greys everything that would still aim at the old session
 * meanwhile — the composer, the display's starter chips (FLOWPAD-2045).
 */
export function useNewBuild(
  process: AgenticProcess | null | undefined,
  pending: boolean,
  onPendingChange: (pending: boolean) => void,
): () => void {
  const { t } = useLingui();
  const { project } = useAgentContext();
  const { navigation } = useDockNavigation();
  const defaultWorkerType = useDefaultWorkerType();

  const start = useCallback(async () => {
    if (pending) return;
    const projectId = project?.id ?? process?.project_id ?? null;
    onPendingChange(true);
    try {
      // No project: the build runs in the instance's chat scratch folder (`createVibeProcessForProject`).
      // An agent's workspace: New is a new chat WITH that agent (its auto prompt, its auto_open).
      const agentTypeId = process?.target_typeid_str?.startsWith(`${Agent.type}-`) ? process.target_typeid_str : null;
      const agent = agentTypeId ? await Agent.getById<Agent>(new TypeId(agentTypeId).id) : null;
      if (agent) {
        const processId = await startAgentSession(agent, projectId);
        await navigation.enterVibe({ processId });
        return;
      }
      rememberLaunch('vibe', ViewMode.Vibe);
      await createVibeProcessForProject({
        projectId,
        workdir: project?.fs_storage_mount_path ?? undefined,
        navigation,
        workerType: defaultWorkerType,
      });
    } catch (error) {
      console.error('[Vibe] Failed to start a new session:', error);
      notify.error({ title: t`Could not start`, message: t`Failed to start the build session.` });
    } finally {
      onPendingChange(false);
    }
  }, [pending, project?.id, project?.fs_storage_mount_path, process, navigation, defaultWorkerType, onPendingChange, t]);

  return useCallback(() => void start(), [start]);
}
