/**
 * What a nano-app and the page that frames it say to each other: every message is `{type: 'flowpad:…', …}`, both
 * ways, and nothing else crosses. This file imports nothing, so an app that runs with no SDK (`guest.ts`) and one
 * that runs with it (`nano.ts`) speak through the same words. Nothing here knows what the app is shown IN.
 *
 *   app → host   ready · size · open · save · output · error
 *   host → app   input (answers ready) · event · theme
 */

/** The app tells the host how tall its content is (`{type, height}`); a host that fits its frame to the app follows it. */
export const NANO_SIZE_MESSAGE = 'flowpad:nano-size';
/** The app asks the host to show it in another slot (`{type, slot}`): in practice, its page. */
export const NANO_OPEN_MESSAGE = 'flowpad:nano-open';
/** A locked app has loaded and asks for what it opens on (`{type}`). */
export const NANO_READY_MESSAGE = 'flowpad:nano-ready';
/** What a locked app opens on (`{type, ...NanoOpened}`). */
export const NANO_INPUT_MESSAGE = 'flowpad:nano-input';
/** A locked app keeps something for its next visit (`{type, saved}`). */
export const NANO_SAVE_MESSAGE = 'flowpad:nano-save';
/** The host tells the app something happened (`{type, name, data}`): `app.on(name, …)`. */
export const NANO_EVENT_MESSAGE = 'flowpad:nano-event';
/** The app tells the host something (`{type, name, data}`): `app.emit(name, …)`. */
export const NANO_OUTPUT_MESSAGE = 'flowpad:nano-output';
/** The app's own script failed (`{type, message}`). */
export const NANO_ERROR_MESSAGE = 'flowpad:nano-error';
/** The host's look: dark or light, and the values of its colour tokens. */
export const THEME_MESSAGE = 'flowpad:theme';
/** The app asks for that look (`{type}`): one sent before it listened is gone. */
export const SKIN_PLEASE_MESSAGE = 'flowpad:skin-please';

/** Esc was pressed in the page and it did not use it (`{type}`): the script every served page carries says so. */
export const ESCAPE_MESSAGE = 'flowpad:escape';

/** The name of a slot, as a file declares it (`data-slot`). `page` is always there; the others are the host's to name. */
export type NanoSlot = string;

/** The host's look, as a locked app wears it: it can load no stylesheet, so it is handed the values. */
export interface NanoSkin {
  theme: 'light' | 'dark';
  /** Reading direction of the person's language. */
  dir: 'ltr' | 'rtl';
  /** CSS custom properties by name (`--background`), as the host draws them now. */
  tokens: Record<string, string>;
}

/** Everything a locked app is handed when it opens. */
export interface NanoOpened {
  /** The slot to show, or several: the first the file declares. */
  slot: NanoSlot | readonly NanoSlot[];
  input: { kind: string; value: Record<string, unknown> } | null;
  saved: unknown;
  skin: NanoSkin;
}

export interface HostMessage {
  type: string;
  [key: string]: unknown;
}

/** Whether a host frames this page. A page opened on its own has no one to ask. */
export function hasHost(): boolean {
  return window.parent != null && window.parent !== window;
}

/** Send the host a message (`{type: 'flowpad:…', …}`). Nothing happens without a host. */
export function postToHost(message: HostMessage): void {
  if (hasHost()) window.parent.postMessage(message, '*');
}

/** Hear the messages of one `type` that the other side sends. Returns the function that stops listening. */
export function onHostMessage<T extends { type: string }>(type: string, handler: (data: T) => void): () => void {
  const listener = (event: MessageEvent) => {
    const data = event.data as { type?: string } | null;
    if (data?.type === type) handler(data as T);
  };
  window.addEventListener('message', listener);
  return () => window.removeEventListener('message', listener);
}
