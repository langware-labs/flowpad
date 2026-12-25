/**
 * The two drivers a session has ONE of, selected per project and machine: a browser driver
 * (`flow_sdk/builtin/browser_driver.py`) and a secret manager
 * (`flow_sdk/builtin/secret_manager.py`). Each is a shipped folder asset; the row carries its
 * manifest. Their editors are `apps/driver-editor.ts`. A cloud driver
 * (`flow_sdk/builtin/cloud_driver.py`) is the same kind of asset, with nothing to select:
 * the command line of one cloud provider, signed in on this machine.
 */
import { APIEntity, dataManager, registerEntity } from '../APIEntity';
import { ActionInfo } from '../models/ActionInfo';

/** One field a configured instance of a driver takes (`ConfigFieldSpec`). */
export interface DriverConfigField {
  name: string;
  label: string;
  required: boolean;
}

@registerEntity
export class BrowserDriver extends APIEntity<BrowserDriver> {
  static type: string = 'browser_driver';

  title: string = '';
  description: string = '';
  /** How each supported worker reaches it, by vendor key; `*` is every other worker. */
  workers: Record<string, { attach: 'mcp_server' | 'harness_extension'; setup: string }> = {};
  /** Flowpad starts and owns the window, on a profile of its own. */
  managed: boolean = false;
  apps: string[] = [];
  probe: 'cdp' | 'extension' = 'cdp';
  config_fields: DriverConfigField[] = [];
  defaults: Record<string, string> = {};
  tool_prefixes: string[] = [];
  install_url: string = '';

  /** Field defaults run AFTER the base constructor's assign and would blank the row (see
   *  `DataDriver`'s constructor for the full note); assign again once they have run. */
  constructor(json: Record<string, unknown> | undefined = undefined) {
    super(json as never);
    if (json) dataManager.deepAssign(this, json);
  }
}

@registerEntity
export class SecretManager extends APIEntity<SecretManager> {
  static type: string = 'secret_manager';

  title: string = '';
  description: string = '';
  /** What a vault of this manager is configured with. */
  config_fields: DriverConfigField[] = [];

  /** As `BrowserDriver`: assign again after the field defaults have run. */
  constructor(json: Record<string, unknown> | undefined = undefined) {
    super(json as never);
    if (json) dataManager.deepAssign(this, json);
  }
}

/** A cloud command line was signed in or out here, by any window (`CHANGED_TAG`, `flow_sdk/core/cloud_drivers.py`). */
export const CLOUD_DRIVER_CHANGED_TAG = 'cloud_driver.changed';

/** A cloud command line's sign-in on this machine (`CloudAccessSpec`). Never a credential. */
export interface CloudAccessState {
  state: 'signed_in' | 'signed_out' | 'not_installed';
  /** Who is signed in; '' when nobody is. */
  account: string;
  can_login: boolean;
  can_logout: boolean;
  /** Why a login or a logout did not work. */
  detail: string;
  /** A login runs: the person is being asked in a browser. */
  waiting: boolean;
  /** The last login did not work, until the next one or until it is signed in. */
  failed: boolean;
  /** The browser its login opens in, by id; '' is the default browser. */
  browser?: string;
  /** What this computer's default browser is called; '' when that is not known. */
  default_browser?: string;
  /** The browsers that can be linked; empty when its login cannot be pointed at one. */
  browsers?: { id: string; name: string }[];
}

@registerEntity
export class CloudDriver extends APIEntity<CloudDriver> {
  static type: string = 'cloud_driver';

  title: string = '';
  description: string = '';
  // `icon` is the base entity's: the manifest's mark (`brands.gcp`), else the type's glyph.
  /** The provider's own page, `{project}` filled with a cloud project's id; '' when it has none. */
  console_url: string = '';

  /** As `BrowserDriver`: assign again after the field defaults have run. */
  constructor(json: Record<string, unknown> | undefined = undefined) {
    super(json as never);
    if (json) dataManager.deepAssign(this, json);
  }

  // No method may carry the name of a manifest field (`login`, `logout`, `status`, `account`): the row's value
  // is assigned over it.

  /** Whether the command line is signed in here, and as whom. It asks nothing of the person. `known`: the backend's
   *  last answer, for a window told that it changed; the command line is not run again. */
  access(known = false, signal?: AbortSignal): Promise<CloudAccessState> {
    return this.call('access', 'GET', known ? { known } : undefined, signal);
  }

  /** Sign it in: the provider's own page opens in a browser, and this answers when it is finished. */
  signIn(): Promise<CloudAccessState> {
    return this.call('login', 'POST');
  }

  /** Sign it out — for every terminal on this computer. */
  signOut(): Promise<CloudAccessState> {
    return this.call('logout', 'POST');
  }

  /** Stop a login that runs: nobody is asked any more. */
  cancel(): Promise<CloudAccessState> {
    return this.call('cancel', 'POST');
  }

  /** The browser its login opens in, on this computer; '' is the default browser. */
  linkBrowser(browser: string): Promise<CloudAccessState> {
    return this.call('browser', 'POST', { browser });
  }

  private call(
    action: string,
    method: 'GET' | 'POST',
    given?: Record<string, string | boolean>,
    signal?: AbortSignal,
  ): Promise<CloudAccessState> {
    const info = new ActionInfo(action, CloudDriver.type, String(this.id), method);
    if (signal) info.abortSignal = signal;
    if (given) info[method === 'GET' ? 'queryParameters' : 'bodyParameters'] = given;
    return dataManager.callAction<undefined, CloudAccessState>(info);
  }
}
