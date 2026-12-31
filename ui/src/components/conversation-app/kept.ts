import { dataContext, WebApp } from '@sdk';
import type { AppPlace } from '@sdk/entities/micro-app';

/**
 * What an app keeps for its next visit to a conversation. Flowpad on this computer holds it, so every window and browser
 * has the same. The hub holds nothing for an app: there it stays in this browser.
 */
const nameOf = ({ app, conversation }: AppPlace) => `conversation-app:${app}:${conversation}`;

/** What is on its way to Flowpad, per place. One is sent at a time, and then only the newest: an app may save on every key. */
const sending = new Map<string, { saved: unknown; done: Promise<void> }>();

export async function readKept(place: AppPlace): Promise<unknown> {
  const name = nameOf(place);
  const onItsWay = sending.get(name);
  if (onItsWay) return onItsWay.saved;
  if (!dataContext.caps.localFiles) return JSON.parse(localStorage.getItem(name) ?? 'null');
  return (await WebApp.pageData(place))?.saved ?? null;
}

export function keep(place: AppPlace, saved: unknown): Promise<void> {
  const name = nameOf(place);
  const onItsWay = sending.get(name);
  if (onItsWay) {
    onItsWay.saved = saved;
    return onItsWay.done;
  }
  const one = { saved, done: Promise.resolve() };
  const send = async () => {
    if (!dataContext.caps.localFiles) return localStorage.setItem(name, JSON.stringify(saved ?? null));
    let sent: unknown;
    do {
      sent = one.saved;
      await WebApp.savePageData(sent, place);
    } while (one.saved !== sent);
  };
  sending.set(name, one);
  return (one.done = send().finally(() => sending.delete(name)));
}
