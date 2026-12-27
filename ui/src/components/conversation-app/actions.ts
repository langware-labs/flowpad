import { CHANNEL_ACT } from '@sdk/apps/conversation-app';
import type { Conversation } from '@sdk/entities/conversation';
import { CARD_FILE, type FlowMessage } from '@sdk/entities/flow-message';
import { valueAt } from '@src/components/value-viewer/value-file';
import type { NavigationActions } from '@src/navigation/NavigationActions';
import { SHIPPED_APP } from './shipped-actions';

/** What an action works on: the conversation on screen. An app names messages by id and never brings one. */
export interface ActionContext {
  conversation: Conversation;
  message: (id: unknown) => FlowMessage;
  /** Bring a message into view. */
  showMessage: (id: string) => void;
  navigation: NavigationActions;
  /** How long (ms) the person has been in this window without a break. Counted for App access only
   *  (`useConversationApp`); 0 in any other app. */
  focusedFor: () => number;
}

export type Action = (context: ActionContext, args: Record<string, unknown>) => unknown;

/** The value a message is drawn by (its `card.value.json`), or null: it carries none, or it cannot be read here. */
function cardOf(message: FlowMessage) {
  const card = message.attachment?.find((a) => a.local_path?.split('/').pop() === CARD_FILE);
  return card ? valueAt(card.local_path!) : null;
}

const words = (value: unknown) => (typeof value === 'string' ? value : '');

/** Read or show what the app was already given. Any app may. */
const ANY_APP: Record<string, Action> = {
  'message.show': ({ message, showMessage }, args) => showMessage(message(args.message).id ?? ''),
  'message.value': ({ message }, args) => cardOf(message(args.message)),
};

/** Whether an app may have this done. One rule: what is refused when it is asked for is not drawn as a button either. */
export const mayDo = (name: string, shipped: boolean) =>
  Object.hasOwn(ANY_APP, name) || (shipped && Object.hasOwn(SHIPPED_APP, name));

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
  if (name === CHANNEL_ACT && pressed) return context.conversation.act(words(args.action), words(args.text));
  if (!mayDo(name, shipped)) throw new Error(`This app may not do that: ${name}`);
  return (ANY_APP[name] ?? SHIPPED_APP[name])(context, args);
}
