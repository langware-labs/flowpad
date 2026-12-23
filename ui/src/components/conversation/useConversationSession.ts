import { t } from '@lingui/core/macro';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { AgenticProcess, Conversation, FlowMessage, ProcessKind, type Project, TypeId, isSessionError } from '@sdk';
import { notify } from '@src/notifications';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { mostRecentProcess } from '@src/utils/process-recency';
import type { WorkerType } from './conversation-session-constants';
import { AUTOMATE_ROLE, SESSION_ROLE, hasSessionRole, isConversationSession } from './conversation-session-role';
import { type ConversationProject, savedOrScratch } from './useConversationProject';
import { buildAutomateMessagePrompt } from './prompt-building';

/** Undo of a message launch's stamp (`startConversationWorker`): the message leaves the session's
 *  context, and with it the session's chip leaves the message. Resolves to whether it did. */
export async function detachMessageFromSession(session: AgenticProcess, messageId: string): Promise<boolean> {
  try {
    await session.unshareContextEntities(new TypeId(FlowMessage.type, messageId));
    return true;
  } catch (err) {
    console.error('[useConversationSession] detach message failed', err);
    notify.error({ title: t`Could not detach the message from the session` });
    return false;
  }
}

/**
 * Start a worker session for a conversation — the action, and only that. It is
 * handed the project (null = no project: the instance's scratch folder); it does
 * not ask for one, save one, or open a tab.
 *
 * A message's session (`messageId`) is stamped with the message — its chip —
 * and keyed to the conversation. A conversation's own session is linked onto
 * the conversation as THE session.
 */
export async function startConversationWorker(opts: {
  conversation: Conversation;
  worker: WorkerType;
  project: Project | null;
  prompt: string;
  messageId?: string;
}): Promise<AgenticProcess> {
  const { conversation, worker, project, prompt, messageId } = opts;
  const convTypeIdString = conversation.id ? new TypeId(Conversation.type, conversation.id).toString() : undefined;
  // Every launch keys the process to the conversation (the chip query matches on it); a
  // message launch also stamps the message — `useMessageSessions` reads that back as the chip.
  const messageTypeIdString = messageId ? new TypeId(FlowMessage.type, messageId).toString() : undefined;
  const shared = [convTypeIdString, messageTypeIdString].filter((x): x is string => !!x);
  // Run in the chosen project with the Flowpad Assistant mounted, route the first
  // prompt through the queue, and stamp the Conversation kind.
  const proc = await AgenticProcess.launch({
    workerType: worker,
    workdir: project?.fs_storage_mount_path ?? undefined,
    projectId: project?.id ?? undefined,
    scratch: !project,
    launchPrompt: prompt,
    title: conversation.title?.trim() || undefined,
    enableAssistant: true,
    processType: ProcessKind.Conversation,
    sharedContextEntities: shared.length ? shared : undefined,
    ...(convTypeIdString ? { target: convTypeIdString } : {}),
    open: false,
  });
  // Save the worker into the conversation's context so it surfaces as the
  // conversationProcess. A message's own session is not the conversation's:
  // its `target` already keys it to the conversation for the chip query.
  if (proc.id && !messageId) {
    try {
      await conversation.shareContextEntities(new TypeId(AgenticProcess.type, proc.id), { data: SESSION_ROLE });
    } catch (linkErr) {
      console.error('[useConversationSession] failed to link process to conversation', linkErr);
    }
  }
  return proc;
}

/**
 * "Automate messages like this": a background session that builds the automation with the auto-stream-inbox skill.
 * It opens no tab and asks for no project (the saved one, else the scratch folder); the message shows it.
 */
export async function startAutomateSession(opts: {
  conversation: Conversation;
  messageId: string;
  worker: WorkerType;
  request: string;
}): Promise<AgenticProcess> {
  const { conversation, messageId, worker, request } = opts;
  const convTypeId = new TypeId(Conversation.type, conversation.id);
  const messageTypeId = new TypeId(FlowMessage.type, messageId);
  const choice = await savedOrScratch({ conversation }).resolveProject({ allowScratch: true });
  const project = choice.kind === 'project' ? choice.project : null;
  const title = conversation.title?.trim();
  return AgenticProcess.launch({
    workerType: worker,
    workdir: project?.fs_storage_mount_path ?? undefined,
    projectId: project?.id ?? undefined,
    scratch: !project,
    launchPrompt: buildAutomateMessagePrompt(convTypeId, messageTypeId, request),
    title: title ? t`Automate: ${title}` : t`Automate messages`,
    enableAssistant: true,
    target: convTypeId.toString(),
    sharedContextEntities: [messageTypeId.toString()],
    sharedContextEntityData: { [messageTypeId.toString()]: AUTOMATE_ROLE },
    background: true,
  });
}

/**
 * The single launch/open lifecycle for a conversation's owning worker session.
 *
 * A conversation has at most one "conversationProcess" — the newest AgenticProcess
 * linked onto the conversation's `sharedContextEntities` as its session
 * (`isConversationSession`): launched from it, or a session that wrote into it
 * through `flow conversation send/new` (the backend links those). This hook is the one
 * source of truth shared by the conversation header and the Context drawer so
 * the two never disagree: a conversationProcess is present (⇒ Open) or absent
 * (⇒ launch toolbar) — never neither.
 *
 *  - `launch(worker)` sends the prompt to the conversationProcess when one of
 *    that worker type exists and has not failed (queued if it is busy), and
 *    opens it. Otherwise it composes four separate steps: resolve the project
 *    (`project.resolveProject` — saved, or asked), start the worker in it
 *    (`startConversationWorker`), open its tab, and remember a fresh pick
 *    (`project.rememberProject`). Remembering is not awaited and cannot stop a start.
 *  - `launch(worker, prompt, messageId)` — a launch from a message — always starts
 *    that message's OWN session.
 *  - `open()` navigates to the live shell of the existing conversationProcess.
 */
export function useConversationSession(opts: {
  conversation: Conversation | null;
  /** The conversation's project questions (`useConversationProject`). Omitted on a
   *  surface with no picker: the saved project, else the scratch folder. */
  project?: ConversationProject;
  /** Builds the first instruction placed on the worker's queue. The drawer
   *  supplies the full context-aware prompt; the header a lighter one. */
  buildPrompt: () => string;
}): {
  conversationProcess: AgenticProcess | null;
  starting: boolean;
  /** `prompt` overrides `buildPrompt` for this one launch (e.g. a message's ⋮ menu);
   *  `messageId` stamps that message on the session, which shows as a chip on it. */
  launch: (worker: WorkerType, prompt?: () => string, messageId?: string) => void;
  open: () => void;
} {
  const { conversation, project: projectApi, buildPrompt } = opts;
  const { navigation } = useDockNavigation();
  const [starting, setStarting] = useState(false);

  // The conversationProcess is whatever AgenticProcess is linked directly on the
  // conversation as its session (`startConversationWorker` links it there, with the
  // role). On a cold load the linked process isn't necessarily in the entity cache yet — so we FETCH each linked agentic_process by id (cache-first,
  // network fallback) into local state rather than reading cache-only, which
  // would render the launch toolbar until something else happened to fetch it.
  //
  // Key on the shared-entity CONTENT, not the entity ref: shareContextEntities
  // mutates the conversation in place (same object identity), so a ref-only dep
  // would miss the new link after a launch.
  const processTids = conversation?.contextOfType(AgenticProcess.type, 'shared') ?? [];
  // The role marker can land on an entry already linked, so it is part of the key.
  const sharedKey = processTids
    .map((t) => `${t.toString()}${conversation && hasSessionRole(conversation, t.id) ? ':s' : ''}`)
    .join(',');
  const [linkedProcesses, setLinkedProcesses] = useState<AgenticProcess[]>([]);
  useEffect(() => {
    let cancelled = false;
    void Promise.all(
      processTids.map(
        (t) =>
          AgenticProcess.getByIdFromCache<AgenticProcess>(t.id) ??
          AgenticProcess.getById<AgenticProcess>(t.id).catch(() => null),
      ),
    ).then((procs) => {
      if (!cancelled) setLinkedProcesses(procs.filter((p): p is AgenticProcess => !!p));
    });
    return () => {
      cancelled = true;
    };
    // processTids is rebuilt each render; sharedKey is the stable content key.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sharedKey]);

  const conversationProcess = useMemo<AgenticProcess | null>(
    () =>
      conversation ? mostRecentProcess(linkedProcesses.filter((p) => isConversationSession(conversation, p))) : null,
    // sharedKey carries the role markers: the conversation is mutated in place.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [linkedProcesses, sharedKey, conversation],
  );

  // `launch` reads the process through a ref so status churn doesn't change its identity.
  const processRef = useRef(conversationProcess);
  processRef.current = conversationProcess;

  const sendToSession = useCallback(
    (target: AgenticProcess, prompt: () => string = buildPrompt) => {
      void navigation.openShellProcess(target.id);
      // Idle: runs now (resolves when the turn ends). Busy: queued.
      target
        .promptOrEnqueue(prompt())
        .catch((err) => {
          console.error('[useConversationSession] send to session failed', err);
          notify.error({ title: t`Failed to send to the session` });
        });
    },
    [buildPrompt, navigation],
  );

  // One start at a time; a ref so a click during a start is refused without a stale read.
  const startingRef = useRef(false);

  const launch = useCallback(
    (worker: WorkerType, prompt: () => string = buildPrompt, messageId?: string) => {
      if (!conversation || startingRef.current) return;
      // Reuse the conversation's own session: same worker type, not failed. A message
      // launch never does — each message's session is started separately.
      const existing = processRef.current;
      if (!messageId && existing && existing.worker_type === worker && !isSessionError(existing.status)) {
        sendToSession(existing, prompt);
        return;
      }
      const { resolveProject, rememberProject } = projectApi ?? savedOrScratch({ conversation });
      void (async () => {
        // 1. Which project — the saved one, or asked. Cancelled: nothing starts.
        const choice = await resolveProject({ allowScratch: true });
        if (choice.kind === 'cancelled' || startingRef.current) return;
        const project = choice.kind === 'project' ? choice.project : null;
        // 2. Remember a fresh pick for next time — on its own, not awaited: it cannot hold up or stop the start.
        if (choice.kind === 'project' && choice.picked) void rememberProject(choice.project);
        startingRef.current = true;
        setStarting(true);
        try {
          // 3. Start the worker there.  4. Open its tab.
          const proc = await startConversationWorker({ conversation, worker, project, prompt: prompt(), messageId });
          proc.openTerminalDock();
        } catch (err) {
          console.error('[useConversationSession] start session failed', err);
          notify.error({ title: t`Failed to start session` });
        } finally {
          startingRef.current = false;
          setStarting(false);
        }
      })();
    },
    [conversation, projectApi, buildPrompt, sendToSession],
  );

  const open = useCallback(() => {
    if (!conversationProcess?.id) return;
    void navigation.openShellProcess(conversationProcess.id);
  }, [conversationProcess, navigation]);

  return { conversationProcess, starting, launch, open };
}
