/**
 * `ConnectionSpec` — one connection, whatever kind it is.
 *
 * The TypeScript mirror of the backend `DataSpec`
 * (`flow_sdk/core/connections/types.py`), maintained by hand 1:1, the same way
 * `llm-source.ts` mirrors `LLMSource`.
 *
 * The screen used to fold four separate fetches itself, which put the definition
 * of "connected" in the browser and let two surfaces disagree about the same
 * credential. The backend composes the list now; this is the shape it sends.
 */

/** What KIND of thing a connection is — four different credential lifetimes. */
export enum ConnectionKind {
  /** A provider grant, refreshed against that provider. */
  OAuth = 'oauth',
  /** Env-var values in one project's environment. Project-scoped. */
  ApiKey = 'api_key',
  /** This instance's own hub account. */
  Flowpad = 'flowpad',
  /** A vendor CLI's own session — only that CLI can spend it. */
  Harness = 'harness',
}

/**
 * What can be said about it right now.
 *
 * `Unknown` is a real answer, not a hedge: a harness login's state lives on a
 * non-persisted field, so "nobody has asked" is the normal reading after a
 * restart and must never be rendered as "not connected".
 */
export enum ConnectionState {
  Connected = 'connected',
  Disconnected = 'disconnected',
  NeedsReauth = 'needs_reauth',
  Unknown = 'unknown',
  /** A harness whose CLI is not on this machine — reported, not hidden. */
  NotInstalled = 'not_installed',
  /** A sign-in is in flight (a device login, a hub login). */
  SigningIn = 'signing_in',
  /** No login to have: a harness with no account of its own (it spends a key). */
  NA = 'n_a',
}

export interface ConnectionSpec {
  /** The id WITHIN its kind: a provider name, a credential definition's name,
   *  `flowpad`, or a worker type. */
  provider: string;
  /** The provider's scope group (Google's `gmail`), each with its own sign-in. The provider's first row is its
   *  default group; a row per further group follows it. Optional: an older backend omits it. */
  group?: string;
  display_name: string;
  kind: ConnectionKind;
  state: ConnectionState;
  /** Coarser than `state`; kept because the SDK and CLI both read it. */
  connected: boolean;
  /** The resolver's own sentence. Render it verbatim — the backend is the only
   *  side that knows why, and rewriting it here is how a status starts lying. */
  detail: string;
  identity: string;
  /** WHICH of the person's accounts at the provider this row is (`identity` is the same account as a person
   *  reads it): each has its own sign-in. Empty: the only account. Optional: an older backend omits it. */
  account_key?: string;
  /** WHAT KIND of account this is, in the vendor's own words — "Anthropic
   *  account · Max", "GitHub account". Empty when the provider does not say;
   *  render nothing rather than a guess about someone's billing. */
  account: string;
  /** HOW it signs in: `oauth`, `device` (a vendor CLI's own login) or `api_key`.
   *  Empty on an OAuth grant, whose flow is the provider catalogue's `kind`.
   *  Optional: an older backend omits it. */
  sign_in?: 'oauth' | 'device' | 'api_key' | '';
  icon: string;
  /** `machine` or `project`. Only API-key credentials are project-scoped. */
  scope: string;
  credential_ref: string;
  /** OAuth scopes the grant asks for. */
  scopes: string[];
  /** Recorded for this account's token. Empty or absent when the grant is unknown. */
  granted_scopes?: string[];
  /** The env vars an API-key credential is made of. Names only, never values. */
  env_vars: string[];
}
