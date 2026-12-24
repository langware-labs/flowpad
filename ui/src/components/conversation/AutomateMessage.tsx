/**
 * "Automate messages like this", on a message: what its Vibe button opens (the automation page beside a chat that uses
 * the auto-stream-inbox skill), and the chip that says how that chat goes.
 */
import { useLingui } from '@lingui/react/macro';
import { t } from '@lingui/core/macro';
import { CircleAlert, Loader2 } from 'lucide-react';
import { Conversation, FlowMessage, TypeId, type AgenticProcess } from '@sdk';
import { newMessageAutomation } from '@src/components/tags/message-tag-navigation';
import type { VibeTask } from '@src/components/vibe-button/open-vibe-task';
import { MODE_ICONS } from '@src/components/view-mode/mode-vocabulary';
import { automateState } from '@src/hooks/conversation/useMessageAutomationSessions';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { AUTOMATE_ROLE } from './conversation-session-role';
import { CHIP_LAYOUT } from './EntityChip';
import { savedOrScratch } from './useConversationProject';

const VibeIcon = MODE_ICONS.vibe;

/** The Vibe button's task on a received message. `from`: the page it is on. Until its automation is saved, the
 *  message has one such chat. */
export function automateMessageTask(message: FlowMessage, from: DockPointer | null): VibeTask {
  const messageId = new TypeId(FlowMessage.type, message.id);
  const conversationId = message.conversation_id ? new TypeId(Conversation.type, message.conversation_id) : null;
  return {
    title: t`Automate messages like this`,
    about: [messageId],
    aboutData: { [messageId.toString()]: AUTOMATE_ROLE },
    target: conversationId ?? undefined,
    task: `Use the auto-stream-inbox skill to automate messages like ${messageId.toUrlString()}.`,
    beside: newMessageAutomation(message, from),
    ask: t`What should happen with messages like this?`,
    chatKey: `automate:${message.id}`,
    start: async () => {
      const conversation = conversationId ? await Conversation.getById<Conversation>(conversationId.id) : null;
      const choice = conversation ? await savedOrScratch({ conversation }).resolveProject({ allowScratch: true }) : null;
      const title = conversation?.title?.trim();
      return {
        projectId: choice?.kind === 'project' ? choice.project.id : null,
        name: title ? t`Automate: ${title}` : undefined,
      };
    },
  };
}

/** How the session that automates messages like this one stands; a click opens it in Vibe. */
export function AutomateSessionChip({ session }: { session: AgenticProcess }) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const state = automateState(session);
  const label = {
    working: t`Automating…`,
    ready: t`Automation ready`,
    needs_you: t`Automation needs you`,
    failed: t`Automation failed`,
  }[state];
  const Icon = state === 'working' ? Loader2 : state === 'failed' ? CircleAlert : VibeIcon;
  return (
    <button
      type="button"
      onClick={() => navigation.openDock(DockPointer.forVibeSession(session.id))}
      title={t`Open the session in Vibe`}
      data-testid="message-automate-chip"
      data-status={state}
      className={`${CHIP_LAYOUT} border text-foreground ${
        state === 'failed' ? 'border-destructive/60 bg-destructive/10' : 'border-violet-500/40 bg-violet-500/10'
      }`}
    >
      <Icon className={`h-3 w-3 shrink-0 ${state === 'working' ? 'animate-spin' : ''}`} />
      <span className="truncate">{label}</span>
    </button>
  );
}
