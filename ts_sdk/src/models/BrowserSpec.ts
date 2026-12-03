/**
 * The browsers a session can be given — mirrors `BrowserSpec` and its enums
 * (flow_sdk/schema/data_spec/browser_driver_spec.py). Every state here is decided on the backend.
 */

/** Whether a transport can be used at all. */
export const BrowserSetup = { Ready: 'ready', NeedsSetup: 'needs_setup' } as const;
export type BrowserSetup = (typeof BrowserSetup)[keyof typeof BrowserSetup];

/** Whether a transport works right now; `live` only ever comes from proof. */
export const BrowserConnection = { Live: 'live', Idle: 'idle', Failed: 'failed' } as const;
export type BrowserConnection = (typeof BrowserConnection)[keyof typeof BrowserConnection];

/** Whose connection it is: this profile's own, or the whole browser's (the profile is not known). */
export const BrowserScope = { Profile: 'profile', Browser: 'browser' } as const;
export type BrowserScope = (typeof BrowserScope)[keyof typeof BrowserScope];

/** One word for a transport on its own browser, derived on the backend from the facts above. A
 *  connection that is the whole browser's (`scope: browser`) leaves it `idle`. */
export const BrowserTransportStatus = {
  Unsupported: 'unsupported',
  NeedsSetup: 'needs_setup',
  Failed: 'failed',
  Live: 'live',
  Idle: 'idle',
} as const;
export type BrowserTransportStatus = (typeof BrowserTransportStatus)[keyof typeof BrowserTransportStatus];

/** One way a browser is reached (`BrowserTransportSpec`). */
export interface IBrowserTransport {
  /** `extension`, `cdp` — open: a new way of reaching a browser is a new word. */
  kind: string;
  /** The browser driver that provides it. */
  driver: string;
  setup: BrowserSetup;
  /** What is missing when `setup` is `needs_setup`: `name` (the person has not set it up), `app` or `extension`. */
  needs: string;
  install_url: string;
  connection: BrowserConnection;
  scope: BrowserScope;
  /** What failed, when a session said. */
  error: string;
  /** This session's worker can use it. */
  supported: boolean;
  status: BrowserTransportStatus;
}

/** One browser a session can be given: an app and one profile of it (`BrowserSpec`). */
export interface IBrowser {
  /** `<app>:<profile>` — what names it everywhere. */
  id: string;
  app: string;
  /** The profile's folder id. */
  profile: string;
  /** One of the person's own profiles, or a profile of Flowpad's own. */
  owner: 'user' | 'flowpad';
  name: string;
  icon: string;
  /** The person hid it from this computer's list; shown only under "All". */
  hidden: boolean;
  /** ISO times of the profile's folder; null where the OS keeps none or it never browsed. */
  created: string | null;
  last_used: string | null;
  /** The ways it is reached, the best first. */
  transports: IBrowserTransport[];
  /** A session can be given it. */
  pickable: boolean;
}
