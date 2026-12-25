import { CHANNEL_ACT } from '@sdk/apps/conversation-app';
import type { Conversation } from '@sdk/entities/conversation';
import type { FlowMessage } from '@sdk/entities/flow-message';

/** What an action works on: the conversation on screen. An app names messages by id and never brings one. */
export interface ActionContext {
  conversation: Conversation;
  message: (id: unknown) => FlowMessage;
  /** Bring a message into view. */
  showMessage: (id: string) => void;
}

type Action = (context: ActionContext, args: Record<string, unknown>) => unknown;

/** Read or show what the app was already given. Any app may. */
const ANY_APP: Record<string, Action> = {
  'message.show': ({ message, showMessage }, args) => showMessage(message(args.message).id ?? ''),
};

/** What a shipped app may do: each runs the SDK function its screen always ran. */
const SHIPPED_APP: Record<string, Action> = {};

/**
 * Do what an app asked for by name. `pressed`: the ask is a button Flowpad drew and the person pressed, which is the
 * only way to a verb of the channel; from inside its own page an app that is not shipped gets `ANY_APP` alone.
 */
export async function runAction(
  { shipped, pressed }: { shipped: boolean; pressed: boolean },
  context: ActionContext,
  name: string,
  args: Record<string, unknown> = {},
): Promise<unknown> {
  if (name === CHANNEL_ACT && pressed) return context.conversation.act(String(args.action ?? ''), String(args.text ?? ''));
  const action = (Object.hasOwn(ANY_APP, name) && ANY_APP[name]) || (shipped && Object.hasOwn(SHIPPED_APP, name) && SHIPPED_APP[name]);
  if (!action) throw new Error(`This app may not do that: ${name}`);
  return action(context, args);
}
