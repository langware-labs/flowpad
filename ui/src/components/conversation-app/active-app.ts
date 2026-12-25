import { FSRef, TypeId, WebApp } from '@sdk';
import type { Conversation } from '@sdk/entities/conversation';
import { LOCAL_COMPUTE_NODE } from '@src/navigation/asset-doc-types';
import { APP_OF_KIND, SHIPPED_APPS } from './shipped';

/** The app that draws a conversation's special parts. */
export interface ActiveApp {
  /** Stable while it is the same app: what its frame is keyed by. */
  key: string;
  /** Comes with Flowpad, so its buttons may do what `actions.ts` lists. */
  shipped: boolean;
  load: () => Promise<string>;
  texts?: () => Record<string, string>;
}

async function pageOf(typeId: TypeId): Promise<string> {
  const app = await WebApp.getById(typeId.id);
  if (!app?.folder) throw new Error('This app is not on this computer');
  const page = [app.folder, app.build && app.build !== '.' ? app.build : null, 'index.html'].filter(Boolean).join('/');
  return new FSRef(page, LOCAL_COMPUTE_NODE).read();
}

/**
 * Which app a conversation is shown through, or null for a plain one. The kind the hub stamped, then the trait its
 * channel declares, then the app THIS computer chose (`Conversation.setApp`). An app somebody shared into the
 * conversation is only a thing in it: sharing never decides what draws your screen.
 */
export function activeAppOf(conversation: Conversation | null | undefined): ActiveApp | null {
  if (!conversation) return null;
  const shipped = SHIPPED_APPS[APP_OF_KIND[conversation.kind ?? ''] ?? conversation.channel_spec?.app ?? ''];
  if (shipped) return { key: shipped.name, shipped: true, load: shipped.load, texts: shipped.texts };
  const chosen = conversation.appTypeId;
  return chosen && { key: chosen.toString(), shipped: false, load: () => pageOf(chosen) };
}
