import { resolveProcessDisplayName } from '@src/components/terminal/process-display-name';
import { useCallback } from 'react';
import { useLingui } from '@lingui/react/macro';
import { Conversation, type Task } from '@sdk';
import { OpenProjectComponent } from '@src/components/open-project-component/open-project-component';
import { useAuth } from '@sdk/react/hooks';
import { useLiveSessionNote } from '@src/hooks/useConversationSessions';
import { buildConversationStatusPrompt, withLiveSessionNote } from './prompt-building';
import { useConversationSession } from './useConversationSession';
import { useConversationProject } from './useConversationProject';
import { ContextWorkerToolbar } from '@src/components/workers/ContextWorkerToolbar';

/**
 * Conversation-header affordance for the conversation's owning worker session.
 * Renders:
 *
 * the shared context-worker launcher: the launch toolbar (claude_code / codex /
 * copilot) until a conversationProcess exists, then **Open** → that session.
 *
 * Self-contained: it owns its own project picker, so it can be dropped into the
 * route header. A launch on a conversation with no project asks for one first
 * and starts in the answer (`useConversationSession`).
 * The header launch opens on the conversation itself — "read it and report its
 * latest status"; the drawer supplies the full context-aware variant.
 *
 * A surface that starts a session on something narrower (the live session, on
 * its latest message) passes its own `buildPrompt`.
 */
export function ConversationHeaderSession({
  conversation,
  task,
  buildPrompt: buildPromptOverride,
  testIdPrefix = 'conversation',
  hideSessionName = false,
}: {
  conversation: Conversation | null;
  task?: Task | null;
  buildPrompt?: () => string;
  testIdPrefix?: string;
  /** A narrow row (a list item): "Open" alone, so the session's name does not crowd out the row's own title. */
  hideSessionName?: boolean;
}) {
  const { t } = useLingui();
  const { project, dialogProps } = useConversationProject(task ?? undefined, conversation ?? undefined);
  // Only called by a launch, which needs a conversation — so it has one here.
  const buildStatusPrompt = useCallback(() => buildConversationStatusPrompt(conversation!.typeId), [conversation]);
  // Whatever the surface asks the worker to start on, it is told about the user's open live session.
  const liveSessionNote = useLiveSessionNote(conversation?.id, useAuth().cloudUser?.id);
  const basePrompt = buildPromptOverride ?? buildStatusPrompt;
  const buildPrompt = useCallback(() => withLiveSessionNote(basePrompt(), liveSessionNote), [basePrompt, liveSessionNote]);
  const { conversationProcess, starting, launch, open } = useConversationSession({
    conversation,
    project,
    buildPrompt,
  });

  if (!conversation) return null;

  return (
    <>
      <ContextWorkerToolbar
        onLaunch={launch}
        hasProcess={!!conversationProcess}
        onOpen={open}
        openTitle={t`Open the conversation session`}
        sessionName={conversationProcess && !hideSessionName ? resolveProcessDisplayName(conversationProcess) : undefined}
        starting={starting}
        testIdPrefix={testIdPrefix}
      />
      <OpenProjectComponent {...dialogProps} />
    </>
  );
}
