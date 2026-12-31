import { useCallback, useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import { Agent, AgenticProcess, lastChatQuery, mostRecentProcess, tabManager, TypeId } from '@sdk';

import { notify } from '@src/notifications';
import { normalizeWorkerType } from '@src/components/workers/worker-types';
import { newSessionViewMode } from '@src/contexts/view-mode-context';
import { DockPointer } from '@src/navigation/DockPointer';
import type { NavigationActions } from '@src/navigation/NavigationActions';
import { explainChatFailure, openNewChat } from '@src/navigation/open-new-chat';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { embedVibeSubagent } from '@src/pages/flow-page/use-start-vibe-session';
import { holdLaunchWatch, releaseLaunchWatch } from './launch-watch';

/**
 * Open an agent: its last chat in this project, else a NEW session as it — in Vibe mode,
 * a new one starting with the agent's auto prompt when it has one.
 *
 *   agent.use()  →  the process (built from the agent's deployment: worker,
 *                   model, permissions, system prompt, dirs, deployment_id),
 *                   with the auto prompt queued (`autoPrompt`)
 *   prepare      →  the vibe SubAgent persona layered UNDER the agent, so the
 *                   vibe pane's `flow show` / mcp-ui contract still applies —
 *                   the agent stays the principal, vibe stays the display
 *                   contract (same call every vibe start path makes) — then
 *                   the queue kick that runs the auto prompt as turn 1. Awaited
 *                   BEFORE the pane opens, so turn 1 is already running.
 *   open         →  the vibe workspace for that process
 *
 * No prompt dialog: opening an agent is continuing the conversation with it.
 * A fresh session is "+ New" on the session bar.
 *
 * The agent is a PARAMETER, not a closure: a list of agent tiles needs one
 * controller for the whole list rather than a hook per row, so `busy` is the
 * id of the agent being launched (the shape `VibeAgentsCard` already uses).
 */
/**
 * Resolve a freshly `use()`d process, make it ready for turn 1, and start it:
 * watch it (watcher-scoped events reach the pane only for a watched process),
 * embed the vibe persona UNDER the agent, then kick the prompt queue — the
 * "session is set up, start" signal that runs the auto prompt `use()` queued.
 * Shared by every opener of an agent session (launcher hook, home page,
 * project auto-launch, deployed panel) so all open with the same stack.
 * Null when the process is not readable — the caller opens it anyway.
 */
export async function prepareAgentSession(processId: string): Promise<AgenticProcess | null> {
  // The queue kick never throws: a refused kick must not read as a failed open.
  const errLog = (e: unknown) => console.warn('[agent-launcher] queue kick failed; auto prompt not started', e);
  const proc = await AgenticProcess.getById<AgenticProcess>(processId);
  if (!proc) {
    console.warn('[agent-launcher] process not readable after use(); vibe persona not embedded', processId);
    // Left queued, the auto prompt would run only after the human's first turn.
    await new AgenticProcess({ id: processId }).drainQueue().catch(errLog);
    return null;
  }
  // A lease the session view (or the process's end) gives back — see launch-watch.ts.
  holdLaunchWatch(proc);
  try {
    // A layer, not the persona: the agent's own system prompt is the identity.
    await embedVibeSubagent(proc, { asPersona: false });
  } catch (e) {
    // No view will open for a failed prepare: nothing else would give the lease back.
    releaseLaunchWatch(proc.id);
    throw e;
  }
  await proc.drainQueue().catch(errLog);
  return proc;
}

/**
 * A NEW session of `agent` acting in `projectId`, ready and started: `use()` with its auto
 * prompt queued, then `prepareAgentSession`. Returns the process id; the caller opens it.
 * For an opener that was asked to START one (the launcher, a launch link) — never a resume.
 * `workerType` is the person's own choice of worker; `autoPrompt: false` leaves turn 1 to the caller.
 */
export async function startAgentSession(
  agent: Agent,
  projectId: string | null,
  { workerType, autoPrompt = true }: { workerType?: string; autoPrompt?: boolean } = {},
): Promise<string> {
  const { process_id } = await agent.use(projectId, autoPrompt, workerType);
  await prepareAgentSession(process_id);
  return process_id;
}

/**
 * A NEW session of the agent `process` is a session of, or null when it is no agent's (or the
 * agent is gone) — what "+ New" starts from, Vibe open or closed. The caller opens it.
 */
export async function startSameAgentSession(
  process: AgenticProcess | null | undefined,
  projectId: string | null,
): Promise<string | null> {
  const target = process?.target_typeid_str;
  if (!target?.startsWith(`${Agent.type}${TypeId.DELIMITER}`)) return null;
  const agent = await Agent.getById<Agent>(new TypeId(target).id);
  return agent ? startAgentSession(agent, projectId) : null;
}

/**
 * "+ New" on a session's own tab (Vibe closed): a new session of the same agent, else a plain chat
 * with the same harness — in the Chat | Terminal last picked. A failure is shown; never rejects.
 */
export async function openNewChatLike(navigation: NavigationActions, process: AgenticProcess): Promise<void> {
  const workerType = normalizeWorkerType(process.worker_type);
  try {
    const processId = await startSameAgentSession(process, process.project_id ?? null);
    if (processId) await navigation.openShellProcess(processId, { viewMode: newSessionViewMode() });
    else await openNewChat(navigation, { workerType, projectId: process.project_id ?? undefined });
  } catch (err) {
    explainChatFailure(err, () => openNewChatLike(navigation, process), workerType);
  }
}

/** `startAgentSession` on the machine of one deployment of `agent`. */
export async function startDeploymentSession(agent: Agent, deploymentId: string): Promise<string> {
  const { process_id } = await agent.useDeployment(deploymentId, true);
  await prepareAgentSession(process_id);
  return process_id;
}

/**
 * Where OPENING an agent lands: its last chat in this project, else a new one — always in Vibe.
 * The one answer for every place an agent is opened (Apps menu, agent tiles, project home).
 * A resumed chat re-applies the agent's `auto_open` (only what is not open yet) — `Agent.resume`.
 */
export async function agentSessionDock(agent: Agent, projectId: string): Promise<DockPointer> {
  // The SDK's rule (`lastChatQuery`), the same one a served page's `<flowpad-agent>` uses (`Agent.lastChat`).
  const last = mostRecentProcess(
    await AgenticProcess.query<AgenticProcess>(lastChatQuery(projectId, agent.typeId.toString(), { keyed: false })),
  );
  let processId: string;
  if (last) {
    processId = last.id;
    await agent.resume(processId).catch((e) => console.warn('[agent-launcher] auto_open on resume failed', e));
    // What the resume re-opened must be in the strip the moment the workspace shows.
    await tabManager.refresh().catch(() => {});
  } else {
    processId = await startAgentSession(agent, projectId);
  }
  return DockPointer.forVibeSession(processId);
}

/** `agentSessionDock` for an agent known only by its typeid; null when the agent is gone. */
export async function agentDockById(agentTypeId: string, projectId: string): Promise<DockPointer | null> {
  const agent = await Agent.getById<Agent>(new TypeId(agentTypeId).id);
  return agent ? agentSessionDock(agent, projectId) : null;
}

export function useAgentLauncher(): {
  launch: (agent: Agent, projectId?: string | null, opts?: { fresh?: boolean }) => Promise<void>;
  busyId: string | null;
} {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const [busyId, setBusyId] = useState<string | null>(null);

  const launch = useCallback(
    async (agent: Agent, projectId?: string | null, { fresh = false }: { fresh?: boolean } = {}) => {
      setBusyId(agent.id);
      try {
        const project = projectId ?? null;
        if (project && !fresh) {
          navigation.openDock(await agentSessionDock(agent, project), undefined, { topLevel: true });
        } else {
          const processId = await startAgentSession(agent, project);
          await navigation.enterVibe({ processId });
        }
      } catch (e) {
        notify.error({
          title: t`Could not use ${agent.displayName}`,
          message: e instanceof Error ? e.message : t`Starting the session failed.`,
        });
      } finally {
        setBusyId(null);
      }
    },
    [navigation, t],
  );

  return { launch, busyId };
}
