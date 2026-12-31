import { tabManager, type AgenticProcess } from '@sdk';
import { agentOfSession, startSessionLike } from '@src/components/agents/use-agent-launcher';
import { normalizeWorkerType } from '@src/components/workers/worker-types';
import { newSessionViewMode, ViewMode, viewModePtyMode } from '@src/contexts/view-mode-context';
import type { NavigationActions } from './NavigationActions';
import { explainChatFailure, openNewChat } from './open-new-chat';

/** "+ New" on a session's own tab (Vibe closed): a new session of the same agent, else a plain chat with
 *  the same harness, in the Chat | Terminal last picked. A failure is shown; never rejects. */
export async function openNewChatLike(navigation: NavigationActions, process: AgenticProcess): Promise<void> {
  const workerType = normalizeWorkerType(process.worker_type);
  const projectId = process.project_id ?? null;
  try {
    const agent = await agentOfSession(process);
    if (!agent) {
      await openNewChat(navigation, { workerType, projectId: projectId ?? undefined });
      return;
    }
    // A vibe-only agent has no Chat | Terminal; a session on a cloud machine has no terminal here.
    const mode = agent.vibe_only ? ViewMode.Vibe : process.hub_route === true ? ViewMode.Standard : newSessionViewMode();
    // A terminal boots with the auto prompt; run headless first, it would hold the terminal back.
    const processId = await startSessionLike(process, agent, projectId, { startQueue: !viewModePtyMode(mode) });
    // The agent's `auto_open` pages already gave the session a Vibe tab: the switch has to see it.
    await tabManager.refresh().catch(() => {});
    await navigation.switchSessionSurface(processId, mode);
  } catch (err) {
    explainChatFailure(err, () => openNewChatLike(navigation, process), workerType);
  }
}
