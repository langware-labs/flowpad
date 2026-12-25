/** An app that comes with Flowpad: its file, bundled with the UI so the desktop and the hub show the same one. */
export interface ShippedApp {
  name: string;
  /** The app's file (`agentic-assets/webapp/<name>/index.html` of the assistant project). */
  load: () => Promise<string>;
  /** Its words in the person's language; the file itself speaks English. */
  texts?: () => Record<string, string>;
}

/** The apps Flowpad ships, by name. */
export const SHIPPED_APPS: Record<string, ShippedApp> = {};

/** The app of a conversation the hub itself writes, by the kind the hub stamps on it. */
export const APP_OF_KIND: Record<string, string> = {};
