import { CHANNEL_ACT } from '@sdk/apps/conversation-app';
import { FSRef } from '@sdk';
import type { Conversation } from '@sdk/entities/conversation';
import { CARD_FILE, type FlowMessage } from '@sdk/entities/flow-message';
import { LOCAL_COMPUTE_NODE } from '@src/navigation/asset-doc-types';
import type { NavigationActions } from '@src/navigation/NavigationActions';
import { SHIPPED_APP } from './shipped-actions';

/** What an action works on: the conversation on screen. An app names messages by id and never brings one. */
export interface ActionContext {
  conversation: Conversation;
  message: (id: unknown) => FlowMessage;
  /** Bring a message into view. */
  showMessage: (id: string) => void;
  navigation: NavigationActions;
}

export type Action = (context: ActionContext, args: Record<string, unknown>) => unknown;

/** The value a message is drawn by (its `card.value.json`), or null: it carries none, or it cannot be read here. */
async function cardOf(message: FlowMessage): Promise<unknown> {
  const card = message.attachment?.find((a) => a.local_path?.split('/').pop() === CARD_FILE);
  return card ? JSON.parse(await new FSRef(card.local_path!, LOCAL_COMPUTE_NODE).read()) : null;
}

const words = (value: unknown) => (typeof value === 'string' ? value : '');

/** Read or show what the app was already given. Any app may. */
const ANY_APP: Record<string, Action> = {
  'message.show': ({ message, showMessage }, args) => showMessage(message(args.message).id ?? ''),
  'message.value': ({ message }, args) => cardOf(message(args.message)),
};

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
  const action = (Object.hasOwn(ANY_APP, name) && ANY_APP[name]) || (shipped && Object.hasOwn(SHIPPED_APP, name) && SHIPPED_APP[name]);
  if (!action) throw new Error(`This app may not do that: ${name}`);
  return action(context, args);
}
