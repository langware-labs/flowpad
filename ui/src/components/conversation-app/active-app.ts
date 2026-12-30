import { FSRef, isTypeId, TypeId, type WebApp } from '@sdk';
import type { Conversation } from '@sdk/entities/conversation';
import { helpRequestOf, type FlowMessage } from '@sdk/entities/flow-message';
import { LOCAL_COMPUTE_NODE } from '@src/navigation/asset-doc-types';
import { APP_OF_KIND, HELP_REQUEST_APP, SHIPPED_APPS } from './shipped';

/** The app that draws a conversation's special parts. */
export interface ActiveApp {
  /** Stable while it is the same app: what its frame is keyed by. */
  key: string;
  /** The web app it is on this computer; null for one that comes with Flowpad, whose buttons may do what `actions.ts`
   *  lists. */
  webApp: TypeId | null;
}

/** The app's page: from Flowpad itself, or here, its one file or the one in its folder. */
export async function pageOf(app: ActiveApp, here: WebApp | null): Promise<string> {
  if (!app.webApp) return SHIPPED_APPS[app.key]();
  const inFolder = [here?.folder, here?.build && here.build !== '.' ? here.build : null, 'index.html'].filter(Boolean).join('/');
  return new FSRef(here?.page || inFolder, LOCAL_COMPUTE_NODE).read();
}

/**
 * Which app a conversation is shown through, or null for a plain one: of the kind the hub stamped, then the one its
 * channel comes with (shipped with Flowpad, or in the channel's own folder), then of a request for help in it, then the
 * one this person chose, then the one the conversation needs, once it is here. An app somebody shared into the
 * conversation is only a thing in it: what draws your screen is one you have, that you chose or the conversation needs.
 */
export function activeAppOf(
  conversation: Conversation | null | undefined,
  messages: readonly FlowMessage[] = [],
): ActiveApp | null {
  if (!conversation) return null;
  const channels = conversation.channel_spec?.app;
  const name = APP_OF_KIND[conversation.kind ?? ''] || channels || (helpRequestOf(messages) ? HELP_REQUEST_APP : '');
  if (SHIPPED_APPS[name]) return { key: name, webApp: null };
  const here = channels && isTypeId(channels) ? channels : conversation.appTypeId || conversation.required_app?.local;
  const webApp = here ? new TypeId(String(here)) : null;
  return webApp && { key: webApp.toString(), webApp };
}
