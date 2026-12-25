/**
 * The browsers of this machine — mirrors `BrowserSpec` and `BrowserState`
 * (flow_sdk/schema/data_spec/browser_driver_spec.py). Every state here is decided on the backend.
 */

/** This computer's browsers, or the selected one, changed (`CHANGED_TAG`, `flow_sdk/core/browser_drivers.py`). */
export const BROWSERS_CHANGED_TAG = 'browsers.changed';

/** One word for a browser on this machine. `connected` only ever comes from proof. */
export const BrowserRowState = {
  SetupRequired: 'setup_required',
  Ready: 'ready',
  Connected: 'connected',
  Failing: 'failing',
} as const;
export type BrowserRowState = (typeof BrowserRowState)[keyof typeof BrowserRowState];

/** Setup's last round trip to a browser with one worker (`BrowserWorkerCheckSpec`). */
export interface IBrowserWorkerCheck {
  /** The worker type. */
  worker: string;
  /** The vendor's own name for it. */
  title: string;
  ok: boolean;
  at: string;
  error: string;
}

/** One browser of this machine: an app and one profile of it (`BrowserSpec`). */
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
  /** The browser driver that reaches it. */
  driver: string;
  state: BrowserRowState;
  /** What is missing when `state` is `setup_required`: `name` (the person has not set it up), `app` or `extension`. */
  needs: string;
  install_url: string;
  /** What a session said, when `state` is `failing`. */
  error: string;
  /** Setup's last round trip with each worker: one worker can reach a browser another cannot. */
  checks?: IBrowserWorkerCheck[];
  /** The one thing a person can do on its row. */
  action: 'setup' | 'install' | 'open' | 'show';
  /** It is set up: it can be selected and a session can be given it. */
  pickable: boolean;
}
