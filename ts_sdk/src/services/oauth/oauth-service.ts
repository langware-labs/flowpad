import { EventEmitter } from 'events';
import { ActionInfo } from '../../models/ActionInfo';
import { dataContext } from '../../FlowSync/context';
import { dataManager } from '../../APIEntity';
import { OAuthMessage } from '../../websocket';
import { TypeId } from '../../models/TypeId';
import {
  EntityEnv,
  EnvVarType,
  oauthProviderDisplayName,
  type OAuthAccount,
  type OAuthScopeGroup,
} from '../../models/env_var';
import { connectionManager } from '../../websocket';
import { BrowserAuthWindow, MockAuthWindow, OAuthWindow } from './oauth-window';

// OAuth Provider Constants
export const OAUTH_PROVIDERS = {
  GITHUB: 'github',
  SLACK: 'slack',
  FLOWPAD_CLOUD: 'flowpad_cloud',
} as const;

export enum ConnectionStatus {
  DISCONNECTED = 'DISCONNECTED',
  AVAILABLE = 'AVAILABLE',
  CONNECTED = 'CONNECTED',
  /** Held but dead: the hub's refresh was permanently refused, so the row must
   *  offer Connect rather than claim success. Distinct from DISCONNECTED — we
   *  still hold a credential, it just no longer works. */
  NEEDS_REAUTH = 'NEEDS_REAUTH',
}

export enum OAuthStatus {
  SUCCESS = 'success',
  CANCELLED = 'cancelled',
  ERROR = 'error',
}

export enum OAuthEventType {
  OAUTH_MSG = 'on_oauth_msg',
  WINDOW_CLOSE = 'on_window_close',
  OAUTH_FLOW_COMPLETE = 'on_oauth_flow_complete',
  /** A stored credential was dropped. Deliberately NOT a flow completion: no
   *  flow ran, so a pending Connect must not treat it as its own success. */
  OAUTH_DISCONNECTED = 'on_oauth_disconnected',
  /** Fired when an OAuth flow requires the user to enter a device code
   *  (RFC 8628). UI listens and renders a modal with `user_code` + verify URL. */
  DEVICE_FLOW_START = 'on_oauth_device_flow_start',
  CODE_FLOW_START = 'on_oauth_code_flow_start',
  /** The provider's page is next, and there is something to say first: what is read and where it goes. The UI
   *  shows it and calls `answer`; the page opens only on a yes. */
  CONSENT_NOTICE = 'on_oauth_consent_notice',
}

/** What a sign-in was for. One provider has several (Google's Drive, Gmail), so its name alone does not say. */
export interface OAuthFlowAsk {
  /** The provider's scope group, as the backend resolved it (`drive`, even when none was asked for). */
  group?: string;
  /** Account selected at launch or identified by the completed consent. */
  account?: string;
  /** The screen that started it: an id of its own, carried back untouched. */
  requester?: string;
}

export interface OAuthConnectOptions extends OAuthFlowAsk {
  reauthorize?: boolean;
  source?: string;
  scopes?: string[];
  addAccount?: boolean;
}

/**
 * Payload emitted by OAUTH_FLOW_COMPLETE — the ONE event a UI should listen to
 * for "an OAuth flow for provider X finished".
 *
 * It is deliberately runtime-agnostic. The desktop backend broadcasts
 * `llm_config_msg` on a completed grant and the hub broadcasts only
 * `oauth_msg`, so a component listening to either raw WS message works on one
 * runtime and silently does nothing on the other. Both paths converge here, as
 * does the device flow (RFC 8628) and `disconnect`.
 */
export interface OAuthFlowCompletePayload extends OAuthFlowAsk {
  provider: string;
  status: OAuthStatus;
  /** Correlates with the flow's state; always set for popup + device flows. */
  oauth_request_id?: string;
  targetEntity?: TypeId;
  /** true/false when an attach was attempted, null when it wasn't. */
  attachSuccess: boolean | null;
}

/** Payload emitted by OAUTH_DISCONNECTED. */
export interface OAuthDisconnectedPayload {
  provider: string;
}

/** Payload emitted by DEVICE_FLOW_START. */
export interface OAuthDeviceFlowPayload {
  provider: string;
  user_code: string;
  verification_uri: string;
  expires_in: number;
  interval: number;
  state: string;
}

export interface OAuthCodeFlowPayload extends OAuthFlowAsk {
  provider: string;
  state: string;
  url: string;
  targetEntity?: TypeId;
  sharedEntityVarName?: string;
}

/** Payload emitted by CONSENT_NOTICE. The words are the provider's owner's (the hub's sign-in definition). */
export interface OAuthConsentNoticePayload {
  provider: string;
  /** The provider's own name, for the button ("Google"). */
  providerTitle: string;
  /** What is connected ("Gmail"). */
  title: string;
  notice: string;
  answer: (goOn: boolean) => void;
}

export interface OAuthProvider {
  name: string;
  display_name: string;
  icon?: string;
  /** Which OAuth grant this provider's flow uses. */
  kind?: OAuthFlowKind;
  /** Scopes the flow will request; empty when the owning side does not publish them. */
  scopes?: string[];
  /** What a person connects at it, each with a sign-in of its own; none: the provider is one thing. */
  groups?: OAuthScopeGroup[];
  /** The accounts signed in to it, per group. */
  accounts?: OAuthAccount[];
}

/** The OAuth grants a provider's flow can use. Mirrors the backend's
 *  `OAuthFlowKind` — shown to the user because the three differ in what they
 *  ask of them and in what the resulting token can do. */
export type OAuthFlowKind = 'code' | 'loopback' | 'device' | 'manual';

/** What a connection test found. */
export interface OAuthTestResult {
  /** true = the provider accepted the token; false = it rejected it;
   *  null = not checked (no probe, or the provider could not be reached). */
  ok: boolean | null;
  /** Who the token belongs to, when the provider says. */
  identity?: string | null;
  account_key?: string | null;
  detail?: string | null;
  code?: string | null;
}

export interface OAuthWaitResult {
  oauth_request_id: string;
  provider: string;
  status: 'pending' | 'success' | 'cancelled' | 'error';
  account_key?: string | null;
  code?: string | null;
  message?: string | null;
}

export interface OAuthConnection {
  id: string;
  provider: string;
  status: ConnectionStatus;
  connectedAt?: Date;
  description?: string;
  hasTokenForOtherProjects?: boolean;
  attachedToCurrentProject?: boolean;
}

export interface OAuthDetachResult {
  remaining_attachment_count: number;
  browser_url?: string;
}

export interface OAuthClientRequestInfo {
  provider: string;
  auth_url: string;
  oauth_request_id: string;
}

export interface OAuthCallbackResponse {
  installed_plugins: any[];
}

/** The backend's own message for a failed OAuth call.
 *
 * These paths fail for reasons the user can act on ("no token yet", "this
 * instance cannot complete a flow for that provider"), and all of that lives in
 * the `{status:'FAIL', message}` envelope. Re-throwing only Axios's
 * "Request failed with status code 500" throws that away, so the toast ends up
 * saying nothing at all. */
function oauthErrorText(error: unknown, fallback: string): string {
  const envelope = (error as { response?: { data?: { message?: string; detail?: string } } })?.response?.data;
  return envelope?.message || envelope?.detail || (error instanceof Error ? error.message : fallback);
}

/** Coerce a backend status into the terminal enum. Anything other than an
 *  explicit success/cancellation is an error — the flow did not grant. */
function toOAuthStatus(raw: string | undefined): OAuthStatus {
  if (raw === OAuthStatus.SUCCESS) return OAuthStatus.SUCCESS;
  if (raw === OAuthStatus.CANCELLED) return OAuthStatus.CANCELLED;
  return OAuthStatus.ERROR;
}

/** The query naming one token of a provider: its scope group and the account, when either is named. */
function whichToken(group?: string, account?: string): Record<string, string> | undefined {
  const named: Record<string, string> = {};
  if (group) named.group = group;
  if (account) named.account = account;
  return Object.keys(named).length ? named : undefined;
}

export class OauthFlow extends EventEmitter {
  public readonly oAuthRequestInfo: OAuthClientRequestInfo;
  public readonly authWindow: OAuthWindow | null = null;
  public readonly startTime: Date;
  public readonly targetEntity?: TypeId;
  public readonly sharedEntityVarName?: string;
  public readonly ask: OAuthFlowAsk;

  constructor(
    oAuthRequestInfo: OAuthClientRequestInfo,
    authWindow: OAuthWindow,
    targetEntity?: TypeId,
    sharedEntityVarName?: string,
    ask: OAuthFlowAsk = {},
  ) {
    super();
    this.ask = ask;
    this.oAuthRequestInfo = oAuthRequestInfo;
    this.startTime = new Date();
    this.authWindow = authWindow;
    this.targetEntity = targetEntity;
    this.sharedEntityVarName = sharedEntityVarName;
  }

  get duration(): number {
    return (Date.now() - this.startTime.getTime()) / 1000;
  }

  get isClosed(): boolean {
    if (this.authWindow) {
      return this.authWindow.isOpen;
    } else {
      console.error(`[OAuthFlow] Window not found for OAuth request: ${this.oAuthRequestInfo.oauth_request_id}`);
      return false;
    }
  }

  public closeWindow(): void {
    if (this.authWindow) {
      this.authWindow.close();
      this.emit(OAuthEventType.WINDOW_CLOSE);
    } else {
      console.error(`[OAuthFlow] Window not found for OAuth request: ${this.oAuthRequestInfo.oauth_request_id}`);
    }
  }

  /** The user closed the consent window, where the window can say so. Returns the unsubscribe. */
  public onWindowClosed(listener: () => void): () => void {
    return this.authWindow?.onClosed?.(listener) ?? (() => {});
  }
}

export class OAuthService {
  private static instance: OAuthService;
  private oAuthFlows: Map<string, OauthFlow> = new Map();
  private codeFlowStates = new Set<string>();

  /** Typed wrapper so every emit site produces the same payload shape. */
  private emitFlowComplete(payload: OAuthFlowCompletePayload) {
    dataManager.emit(OAuthEventType.OAUTH_FLOW_COMPLETE, payload);
  }

  /**
   * Turn an exchanged credential into the one terminal result every caller sees.
   *
   * Verification is deliberately user-scoped: a newly-created credential is
   * not attached to a target entity yet, so a target-scoped probe would reject
   * the credential before we ever got the chance to attach it.  An attach is a
   * second step and its failure does not undo a valid grant.
   */
  private async verifyAndAttach(
    provider: string,
    targetEntity?: TypeId,
    sharedEntityVarName?: string,
    { group, account }: OAuthFlowAsk = {},
  ): Promise<{ status: OAuthStatus; attachSuccess: boolean | null }> {
    try {
      const verification = await this.test(provider, undefined, group, account);
      if (verification.ok !== true) {
        return { status: OAuthStatus.ERROR, attachSuccess: null };
      }
    } catch (error) {
      console.error(`[OAuthService] Verification failed for ${provider}:`, error);
      return { status: OAuthStatus.ERROR, attachSuccess: null };
    }

    if (!targetEntity) {
      return { status: OAuthStatus.SUCCESS, attachSuccess: null };
    }

    try {
      await this.attach(provider, targetEntity, sharedEntityVarName);
      return { status: OAuthStatus.SUCCESS, attachSuccess: true };
    } catch (error) {
      console.error(`[OAuthService] Auto-attach failed for ${provider}:`, error);
      return { status: OAuthStatus.SUCCESS, attachSuccess: false };
    }
  }

  public async onOAuthMessage(data: Pick<OAuthMessage, 'oauth_request_id' | 'status' | 'account_key'>) {
    // Code-entry flows finish through their submitted action response.
    if (this.codeFlowStates.has(data.oauth_request_id)) return;
    const oauthFlow = this.oAuthFlows.get(data.oauth_request_id);
    if (!oauthFlow) {
      // FlowpadCloud is owned by cloudManager — its WS messages don't go through this map.
      if (data.oauth_request_id !== OAUTH_PROVIDERS.FLOWPAD_CLOUD) {
        console.error(`[OAuthService] OAuth flow not found for request id:`, data.oauth_request_id);
        console.error(`[OAuthService] Available flows:`, Array.from(this.oAuthFlows.keys()));
      }
      return;
    }

    oauthFlow.closeWindow();
    this.oAuthFlows.delete(data.oauth_request_id);

    const provider = oauthFlow.oAuthRequestInfo.provider;
    const ask = { ...oauthFlow.ask, account: data.account_key || oauthFlow.ask.account };
    let status = toOAuthStatus(data.status);
    let attachSuccess: boolean | null = null;

    // A callback proves only that an exchange finished. The provider's standard
    // read-only test is the authority for whether the resulting connection
    // works; every surface uses that same action.
    if (status === OAuthStatus.SUCCESS) {
      ({ status, attachSuccess } = await this.verifyAndAttach(
        provider,
        oauthFlow.targetEntity,
        oauthFlow.sharedEntityVarName,
        ask,
      ));
    }

    // A denied/failed grant is reported too: consumers spin on "connecting"
    // until the flow says it ended, whichever way it ended.
    this.emitFlowComplete({
      ...ask,
      provider,
      status,
      oauth_request_id: data.oauth_request_id,
      targetEntity: oauthFlow.targetEntity,
      attachSuccess,
    });
  }

  private constructor() {
    dataManager.on(OAuthEventType.OAUTH_MSG, this.onOAuthMessage.bind(this));
  }

  public static getInstance(): OAuthService {
    if (!OAuthService.instance) {
      OAuthService.instance = new OAuthService();
    }
    return OAuthService.instance;
  }

  public async generateOauthRequestInfo(
    provider: string,
    targetEntity?: TypeId,
    sharedEntityVarName?: string,
  ): Promise<OAuthClientRequestInfo> {
    // Return mock OAuth request info for test providers
    if (provider === 'test_oauth' || provider === 'test_provider') {
      return {
        provider: provider,
        auth_url: 'https://mock-oauth-provider.com/auth',
        oauth_request_id: `test-oauth-request-${Date.now()}`,
      };
    }

    try {
      const actionInfo = new ActionInfo('oauth');

      // Set target entity if provided - this will be part of the path
      if (targetEntity) {
        actionInfo.targetEntity = targetEntity;
      }

      actionInfo.subpath = [provider, 'auth'];
      if (sharedEntityVarName) {
        actionInfo.queryParameters = {
          shared_entity_var_name: sharedEntityVarName,
        };
      }

      const response = await dataManager.callAction<unknown, OAuthClientRequestInfo>(actionInfo);

      if (!response || !response.auth_url) {
        console.error(`[OAuthService] Invalid OAuth response for ${provider}: missing auth_url`);
        throw new Error(`Invalid OAuth response for ${provider}: missing auth_url`);
      }

      return response;
    } catch (error) {
      console.error(`[OAuthService] Error starting OAuth flow for ${provider}:`, error);
      throw new Error(
        `Failed to start OAuth flow for ${provider}: ${error instanceof Error ? error.message : 'Unknown error'}`,
      );
    }
  }

  public async createOAuthPopupWindow(authUrl: string, provider: string): Promise<OAuthWindow | null> {
    // Return mock window object for test providers
    if (provider === 'test_oauth' || provider === 'test_provider') {
      const mockWindow = new MockAuthWindow();
      mockWindow.open(authUrl);
      return new Promise((resolve) => {
        setTimeout(() => resolve(mockWindow), 50);
      });
    }
    const browserWindow = new BrowserAuthWindow();
    browserWindow.open(authUrl);
    return browserWindow;
  }

  public async connect(
    provider: string,
    targetEntity?: TypeId,
    sharedEntityVarName?: string,
    options: OAuthConnectOptions = {},
  ): Promise<OauthFlow | null> {
    try {
      // FlowpadCloud is owned by cloudManager — route there instead of going through
      // the generic OAuth popup machinery used by Slack/GitHub/etc.
      if (provider === OAUTH_PROVIDERS.FLOWPAD_CLOUD) {
        const { cloudManager } = await import('../cloud_login');
        await cloudManager.login();
        return null;
      }

      // Probe the backend's `/auth` response directly so we can branch on the
      // discriminator without forcing a popup for device-flow providers.
      const actionInfo = new ActionInfo('oauth');
      if (targetEntity) actionInfo.targetEntity = targetEntity;
      actionInfo.subpath = [provider, 'auth'];
      actionInfo.carriesInitiator = true;
      const query: Record<string, string> = {};
      if (sharedEntityVarName) query.shared_entity_var_name = sharedEntityVarName;
      // Re-authorize runs the provider's consent even when the hub already
      // holds a valid grant it could simply hand back.
      if (options.reauthorize) query.reauthorize = 'true';
      // The use point this connect is for: its scope group and the scopes it needs come from it.
      if (options.source) query.source = options.source;
      // Named by a caller with no source to read them off: a held grant that lacks one runs the consent again.
      if (options.scopes?.length) query.scopes = options.scopes.join(' ');
      if (options.group) query.group = options.group;
      // Which of the person's accounts to reconnect, or: sign in with another one beside them.
      if (options.account) query.account = options.account;
      if (options.addAccount) query.add_account = 'true';
      if (Object.keys(query).length) actionInfo.queryParameters = query;
      const raw = await dataManager.callAction<unknown, Record<string, unknown>>(actionInfo);
      if (!raw) {
        throw new Error(`Empty OAuth /auth response for ${provider}`);
      }
      // A backend that does not name the group it resolved is taken at what was asked.
      const ask: OAuthFlowAsk = {
        group: typeof raw.group === 'string' ? raw.group : options.group,
        account: typeof raw.account_key === 'string' && raw.account_key ? raw.account_key : options.account,
        requester: options.requester,
      };

      // The backend may have adopted an existing verified hub grant. It has
      // already stored the local token, so there is no browser flow to open.
      if (raw.status === OAuthStatus.SUCCESS) {
        const result = await this.verifyAndAttach(provider, targetEntity, sharedEntityVarName, ask);
        this.emitFlowComplete({
          ...ask,
          provider,
          ...result,
          oauth_request_id: String(raw.oauth_request_id ?? ''),
          targetEntity,
        });
        return null;
      }

      // Device flow (e.g. GitHub): no browser popup; emit an event so the UI can
      // render a code-display modal. Then kick off the long-poll on wait-callback.
      if ((raw as { kind?: string }).kind === 'device') {
        const payload: OAuthDeviceFlowPayload = {
          provider,
          user_code: String(raw.user_code ?? ''),
          verification_uri: String(raw.verification_uri ?? ''),
          expires_in: Number(raw.expires_in ?? 900),
          interval: Number(raw.interval ?? 5),
          state: String(raw.state ?? ''),
        };
        // Attach the completion listener BEFORE emitting DEVICE_FLOW_START so a
        // race between a near-instant SUCCESS broadcast and the modal's own
        // listener can't drop the result. Listener also fires OAUTH_FLOW_COMPLETE
        // so useOAuthConnection.connect() can clear its `isConnecting` spinner.
        const completionHandler = async (msg: { auth_method?: string; oauth_request_id?: string; status?: string }) => {
          if (msg.auth_method !== provider) return;
          if (msg.oauth_request_id && msg.oauth_request_id !== payload.state) return;
          connectionManager.off('on_llm_config_msg', completionHandler);
          let status = toOAuthStatus(msg.status);
          let attachSuccess: boolean | null = null;
          if (status === OAuthStatus.SUCCESS) {
            ({ status, attachSuccess } = await this.verifyAndAttach(provider, targetEntity, sharedEntityVarName, ask));
          }
          this.emitFlowComplete({
            ...ask,
            provider,
            status,
            oauth_request_id: msg.oauth_request_id ?? payload.state,
            targetEntity,
            attachSuccess,
          });
        };
        connectionManager.on('on_llm_config_msg', completionHandler);
        dataManager.emit(OAuthEventType.DEVICE_FLOW_START, payload);

        // Long-poll the wait-callback action; this resolves when GitHub authorizes
        // (or rejects / expires). The backend writes to SOD on success and
        // broadcasts an LlmConfigMessage that the listener above picks up. The
        // backend bounds this at OAUTH_CALLBACK_TIMEOUT and returns
        // `{status: "polling"}` if the user takes longer than that window —
        // polling continues server-side as a background task in that case.
        // Fire-and-forget — the modal + completionHandler own the UX via the broadcast.
        void this.waitCallback(provider, payload.state, targetEntity).catch((err) => {
          console.warn(`[OAuthService] device-flow wait-callback errored for ${provider}:`, err);
        });
        return null;
      }

      if (raw.kind === 'manual') {
        this.codeFlowStates.add(String(raw.oauth_request_id ?? raw.state ?? ''));
        dataManager.emit(OAuthEventType.CODE_FLOW_START, {
          ...ask,
          provider,
          state: String(raw.oauth_request_id ?? raw.state ?? ''),
          url: String(raw.url ?? ''),
          targetEntity,
          sharedEntityVarName,
        } satisfies OAuthCodeFlowPayload);
        return null;
      }

      // Loopback flow (Anthropic et al.): adapt to OAuthClientRequestInfo + popup.
      const toOpen = (answer: Record<string, unknown> | null): OAuthClientRequestInfo => {
        const authUrl = String(answer?.auth_url ?? answer?.url ?? '');
        if (!authUrl) {
          throw new Error(`Invalid OAuth response for ${provider}: missing auth_url`);
        }
        return {
          provider,
          auth_url: authUrl,
          oauth_request_id: String(answer?.oauth_request_id ?? answer?.state ?? ''),
        };
      };
      let oauthRequestInfo = toOpen(raw);
      if (raw.notice) {
        if (!(await this.saidFirst(provider, raw))) {
          await this.cancelFlow(provider, oauthRequestInfo.oauth_request_id, targetEntity);
          this.emitFlowComplete({
            ...ask,
            provider,
            status: OAuthStatus.CANCELLED,
            oauth_request_id: oauthRequestInfo.oauth_request_id,
            targetEntity,
            attachSuccess: null,
          });
          return null;
        }
        // The address passes this machine's gate for one minute only, and reading takes what it takes: open one made now.
        oauthRequestInfo = toOpen(await dataManager.callAction<unknown, Record<string, unknown>>(actionInfo));
      }
      const popupWindow = await this.createOAuthPopupWindow(oauthRequestInfo.auth_url, provider);
      if (!popupWindow) {
        console.error(`[OAuthService] Failed to create popup window`);
        throw new Error(`Failed to create popup window`);
      }
      const oauthFlow = new OauthFlow(oauthRequestInfo, popupWindow, targetEntity, sharedEntityVarName, ask);
      this.oAuthFlows.set(oauthRequestInfo.oauth_request_id, oauthFlow);

      // The hub omits kind for code grants; only loopback grants need wait-callback.
      void this.drivePopupCallback(oauthFlow, String(raw.kind ?? 'code'));

      return oauthFlow;
    } catch (error) {
      console.error(`[OAuthService] OAuth connection failed for ${provider}:`, error);
      const status = (error as { response?: { status?: number } })?.response?.status;
      if (status === 401 || status === 403) {
        throw Object.assign(
          new Error('Connection access denied. This session may not have permission to manage personal connections.'),
          { cause: error },
        );
      }
      throw Object.assign(new Error(oauthErrorText(error, `Could not connect to ${provider}.`)), { cause: error });
    }
  }

  /** Show the sign-in's notice and wait for the person. An app with no window for it goes straight on. */
  private saidFirst(provider: string, raw: Record<string, unknown>): Promise<boolean> {
    return new Promise((answer) => {
      const shown = dataManager.emit(OAuthEventType.CONSENT_NOTICE, {
        provider,
        providerTitle: String(raw.provider_title || provider),
        title: String(raw.title || raw.provider_title || provider),
        notice: String(raw.notice),
        answer,
      } satisfies OAuthConsentNoticePayload);
      if (!shown) answer(true);
    });
  }

  public async submitAuthorizationCode(flow: OAuthCodeFlowPayload, code: string): Promise<void> {
    const action = new ActionInfo('oauth', null, null, 'POST');
    if (flow.targetEntity) action.targetEntity = flow.targetEntity;
    action.subpath = [flow.provider, 'callback'];
    action.bodyParameters = { state: flow.state, code: code.trim() };
    await dataManager.callAction(action);
    const result = await this.verifyAndAttach(flow.provider, flow.targetEntity, flow.sharedEntityVarName, flow);
    this.completeCodeFlow(flow, result);
    if (result.status !== OAuthStatus.SUCCESS) throw new Error('The provider could not verify the connection.');
  }

  public async cancelCodeFlow(flow: OAuthCodeFlowPayload): Promise<void> {
    await this.cancelFlow(flow.provider, flow.state, flow.targetEntity);
    this.completeCodeFlow(flow, { status: OAuthStatus.CANCELLED, attachSuccess: null });
  }

  private completeCodeFlow(
    flow: OAuthCodeFlowPayload,
    result: Pick<OAuthFlowCompletePayload, 'status' | 'attachSuccess'>,
  ): void {
    this.codeFlowStates.delete(flow.state);
    this.emitFlowComplete({
      group: flow.group,
      account: flow.account,
      requester: flow.requester,
      provider: flow.provider,
      oauth_request_id: flow.state,
      targetEntity: flow.targetEntity,
      ...result,
    });
  }

  /**
   * The backend's `wait-callback` for one flow.
   *
   * Both grants that finish somewhere OTHER than this machine go through it —
   * the device grant so the backend polls the provider, the hub-redirected
   * `code` grant so it polls the hub — so the call is built once here rather
   * than twice, subtly differently. What the two do with the ANSWER still
   * differs, and that stays at the call sites: the device flow is told by a
   * broadcast and the backend keeps polling in the background, while a hub flow
   * has no background task and no broadcast that reaches here, so its caller
   * loops until the answer changes.
   */
  private waitCallback(provider: string, state: string, targetEntity?: TypeId): Promise<OAuthWaitResult | null> {
    const wait = new ActionInfo('oauth');
    if (targetEntity) wait.targetEntity = targetEntity;
    wait.subpath = [provider, 'wait-callback'];
    wait.method = 'POST';
    wait.queryParameters = { state };
    wait.bodyParameters = {};
    return dataManager.callAction<unknown, OAuthWaitResult>(wait);
  }

  private async cancelFlow(provider: string, state: string, targetEntity?: TypeId): Promise<OAuthWaitResult | null> {
    const cancel = new ActionInfo('oauth');
    if (targetEntity) cancel.targetEntity = targetEntity;
    cancel.subpath = [provider, 'cancel'];
    cancel.method = 'POST';
    cancel.queryParameters = { state };
    cancel.bodyParameters = {};
    try {
      return await dataManager.callAction<unknown, OAuthWaitResult>(cancel);
    } catch (err) {
      console.warn(`[OAuthService] cancel failed for ${provider}:`, err);
      return null;
    }
  }

  /**
   * Carry a popup grant to its end.
   *
   * A hub grant (`kind: 'code'`) ends on the SERVER: the hub returns the browser
   * to this instance, or pushes its result, and the backend answers THIS tab with
   * an addressed `oauth_msg` (flow_sdk/core/oauth/flows.py). There is nothing to
   * poll — only a window the user abandoned is decided here.
   *
   * A loopback grant needs `wait-callback` to exchange the code the callback
   * captured; it answers once, with the terminal state.
   *
   * Emitting OAUTH_FLOW_COMPLETE is what releases every caller's spinner, so it
   * happens on every exit.
   */
  private async drivePopupCallback(flow: OauthFlow, kind: string): Promise<void> {
    const { oAuthRequestInfo: info, targetEntity } = flow;
    const { provider } = info;
    const finish = async (status: OAuthStatus, accountKey?: string | null) => {
      // HTTP and WebSocket completion share one claim before verification.
      if (!this.oAuthFlows.has(info.oauth_request_id)) return;
      await this.onOAuthMessage({ oauth_request_id: info.oauth_request_id, status, account_key: accountKey });
    };

    if (kind === 'code') {
      this.cancelWhenAbandoned(flow);
      return;
    }

    try {
      const result = await this.waitCallback(provider, info.oauth_request_id, targetEntity);
      const status = String(result?.status ?? '');
      if (status === 'success') {
        await finish(OAuthStatus.SUCCESS, result?.account_key);
      } else if (status === 'cancelled') {
        await finish(OAuthStatus.CANCELLED);
      } else {
        console.warn(`[OAuthService] wait-callback for ${provider} answered ${status || 'nothing'}`);
        await finish(OAuthStatus.ERROR);
      }
    } catch (err) {
      console.warn(`[OAuthService] wait-callback failed for ${provider}:`, err);
      await finish(OAuthStatus.ERROR);
    }
  }

  /**
   * End a hub grant whose consent window the user left — the one decision the client owns.
   *
   * "Closed" is read only where it can be trusted: a web popup is re-checked when
   * this tab regains focus (the desktop's system-browser tab can't be seen, so it
   * never cancels from here). A timer
   * on `popup.closed` would cancel people mid-consent — a COOP provider (claude.ai,
   * Google) severs the popup, which then reads closed while consent is on screen.
   * The backend's cancel answers `success` when the hub had already finished, and
   * stores the local copy before saying so.
   */
  private cancelWhenAbandoned(flow: OauthFlow): void {
    const { oAuthRequestInfo: info, targetEntity } = flow;
    let stopped = false;
    const stop = () => {
      stopped = true;
      window.removeEventListener('focus', onFocus);
      offClosed();
    };
    const check = async () => {
      if (stopped) return;
      if (!this.oAuthFlows.has(info.oauth_request_id)) return stop();
      // `isClosed` reports whether the window is OPEN — an inversion this class carries.
      if (flow.isClosed) return;
      stop();
      const cancelled = await this.cancelFlow(info.provider, info.oauth_request_id, targetEntity);
      if (!this.oAuthFlows.has(info.oauth_request_id)) return;
      const status = cancelled?.status === 'success' ? OAuthStatus.SUCCESS : OAuthStatus.CANCELLED;
      await this.onOAuthMessage({
        oauth_request_id: info.oauth_request_id,
        status,
        account_key: cancelled?.account_key,
      });
    };
    const onFocus = () => void check();
    window.addEventListener('focus', onFocus);
    const offClosed = flow.onWindowClosed(() => void check());
    flow.on(OAuthEventType.WINDOW_CLOSE, stop);
  }

  /**
   * Signal the backend to terminate a running device-flow polling task.
   * Used by the device-flow modal's Cancel button so the backend doesn't keep
   * polling GitHub for the rest of the device-code's lifetime (~15 min).
   */
  public async cancelDeviceFlow(provider: string, state: string): Promise<void> {
    await this.cancelFlow(provider, state);
  }

  /** Result of calling the provider with the stored token.
   *
   *  `ok` is three-valued: true/false are answers, null means the question was
   *  never asked (no probe for this provider, or the provider was unreachable) —
   *  which must not be shown as a pass. */
  public async test(
    provider: string,
    targetEntity?: TypeId,
    group?: string,
    account?: string,
  ): Promise<OAuthTestResult> {
    const actionInfo = new ActionInfo('oauth');
    if (targetEntity) actionInfo.targetEntity = targetEntity;
    actionInfo.subpath = [provider, 'test'];
    const which = whichToken(group, account);
    if (which) actionInfo.queryParameters = which;
    const raw = await dataManager.callAction<unknown, OAuthTestResult>(actionInfo);
    return raw ?? { ok: null, detail: 'No response from the connection test' };
  }

  public async attach(provider: string, targetEntity: TypeId, sharedEntityVarName?: string): Promise<void> {
    try {
      const actionInfo = new ActionInfo('oauth');
      actionInfo.subpath = [provider, 'attach'];
      actionInfo.targetEntity = targetEntity;

      if (sharedEntityVarName) {
        actionInfo.queryParameters = {
          shared_entity_var_name: sharedEntityVarName,
        };
      }

      await dataManager.callAction<unknown, void>(actionInfo);
    } catch (error) {
      console.error(`[OAuthService] OAuth attach failed for ${provider}:`, error);
      throw new Error(oauthErrorText(error, `Failed to attach ${provider} to entity`));
    }
  }

  public async detach(provider: string, targetEntity: TypeId): Promise<OAuthDetachResult> {
    try {
      const actionInfo = new ActionInfo('oauth');
      actionInfo.subpath = [provider, 'detach'];
      actionInfo.targetEntity = targetEntity;

      const response = await dataManager.callAction<unknown, OAuthDetachResult>(actionInfo);

      return response;
    } catch (error) {
      console.error(`[OAuthService] OAuth detach failed for ${provider}:`, error);
      throw new Error(oauthErrorText(error, `Failed to detach ${provider} from entity`));
    }
  }

  public async disconnect(provider: string, group?: string, account?: string): Promise<OAuthDetachResult> {
    try {
      // FlowpadCloud disconnect is owned by cloudManager.
      if (provider === OAUTH_PROVIDERS.FLOWPAD_CLOUD) {
        const { cloudManager } = await import('../cloud_login');
        await cloudManager.logout();
        dataManager.emit(OAuthEventType.OAUTH_DISCONNECTED, { provider } as OAuthDisconnectedPayload);
        return { remaining_attachment_count: 0 } as OAuthDetachResult;
      }

      const actionInfo = new ActionInfo('oauth');
      actionInfo.subpath = [provider, 'disconnect'];
      // No target entity needed for disconnect - it removes the user's token completely
      const which = whichToken(group, account);
      if (which) actionInfo.queryParameters = which;

      const response = await dataManager.callAction<unknown, OAuthDetachResult>(actionInfo);

      if (response?.browser_url) {
        await this.createOAuthPopupWindow(response.browser_url, provider);
      }

      dataManager.emit(OAuthEventType.OAUTH_DISCONNECTED, { provider } as OAuthDisconnectedPayload);

      return response;
    } catch (error) {
      console.error(`[OAuthService] OAuth disconnect failed for ${provider}:`, error);
      throw new Error(`Failed to disconnect ${provider}: ${error instanceof Error ? error.message : 'Unknown error'}`);
    }
  }

  public async getConnectionStatus(provider: string, targetEntity: TypeId): Promise<ConnectionStatus> {
    try {
      const actionInfo = new ActionInfo('oauth');
      actionInfo.subpath = [provider, 'status'];
      actionInfo.targetEntity = targetEntity;

      interface StatusResponse {
        status: string;
        has_token: boolean;
        is_attached: boolean;
      }

      const response = await dataManager.callAction<unknown, StatusResponse>(actionInfo);

      // Convert backend status string to ConnectionStatus enum
      switch (response.status) {
        case 'connected':
          return ConnectionStatus.CONNECTED;
        case 'connected_other_projects':
          return ConnectionStatus.AVAILABLE;
        case 'not_connected':
        default:
          return ConnectionStatus.DISCONNECTED;
      }
    } catch (error) {
      console.error(`[OAuthService] Error checking connection status for ${provider}:`, error);
      return ConnectionStatus.DISCONNECTED;
    }
  }

  /**
   * Get available OAuth providers
   * @returns Promise<OAuthProvider[]> - List of available providers
   */
  public async getAvailableProviders(): Promise<OAuthProvider[]> {
    // Get current user's TypeId
    const userTypeId = dataContext.userTypeId;
    if (!userTypeId) {
      console.error('[OAuthService] No user TypeId available to fetch OAuth providers');
      return [];
    }

    const entityEnv = new EntityEnv(userTypeId);
    const response = await entityEnv.getTable();

    // Transform EntityEnvVars to OAuthProvider[]
    const providers: OAuthProvider[] = response.values
      .filter((envVar) => envVar.var_type === EnvVarType.OAUTH_PROVIDER_ID)
      .map((envVar) => {
        return {
          name: envVar.name,
          display_name: oauthProviderDisplayName(envVar),
          // Icon is stored in visible_value field
          icon: envVar.visible_value || undefined,
        };
      });

    return providers;
  }
}

// Export singleton instance
export const oauthService = OAuthService.getInstance();
