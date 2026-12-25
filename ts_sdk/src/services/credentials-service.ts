/**
 * Credentials — declare, fill and remove credentials in the user or project
 * scope (flow_sdk/app/actions/credentials_action.py).
 *
 * A credential is a `Credential` folder: a named set of environment
 * variables. WHERE its values live is a deployment's (this computer's by default):
 * the scope's `.env.local`, the encrypted vault, or a remote store, per variable.
 * Nothing here ever returns a value — status carries names and
 * presence only. A refused write carries a fixable `error_code` in the standard
 * envelope (`vault-disabled`, `tracked`, `not-ignored`, …).
 */
import { dataManager } from '../APIEntity';
import { ActionInfo } from '../models/ActionInfo';
import { EventBus } from '../tags/EventBus';
import { isHubOnly } from '../utils/hub-runtime';
import { connectionManager } from '../websocket';
import { CLOUD_DRIVER_CHANGED_TAG } from '../entities/selectable-driver';
import type { CredentialRequirement, CredentialVarCommand, CredentialVarKind, CredentialWay } from '../entities/credential';

export type CredentialScopeName = 'user' | 'project';
/** A store a form can choose: the scope's env file, or the vault. */
export type LocalValueStore = 'env' | 'vault';
/** Where a deployment keeps a value: a local store, or a remote store's type. */
export type CredentialValueStore = LocalValueStore | (string & {});

/** This computer's credential environment — every other one is a Deployment's `environment`. */
export const DEFAULT_CREDENTIAL_ENVIRONMENT = 'development';

/** The env file an environment's values live in: `.env.local`, or `.env.<env>.local`. */
export function credentialEnvFileName(environment: string = DEFAULT_CREDENTIAL_ENVIRONMENT): string {
  return environment === DEFAULT_CREDENTIAL_ENVIRONMENT ? '.env.local' : `.env.${environment}.local`;
}

export interface CredentialVarStatus {
  env_var: string;
  label: string;
  hint: string;
  placeholder: string;
  pattern: string;
  help_url: string;
  secret: boolean;
  /** What this deployment needs: the var's own requirement, raised to `MUST` when the deployment
   *  requires it. Read through `isRequired` — never for truth. */
  required: CredentialRequirement;
  /** `file`: the value is a file's content, kept as a file; the variable holds its path.
   *  `cli`: nothing is stored — a command-line tool holds the sign-in. `oauth`: nothing is stored —
   *  the connection holds the grant. */
  kind: CredentialVarKind;
  /** The store the chosen deployment keeps this variable in; `cli` for a `cli` variable. */
  store: CredentialValueStore;
  /** A value exists in that store; for a `cli` variable, its check passed. */
  present: boolean;
  /** Where this variable's shared value lives (`{vault, key}`); absent: not published yet. */
  secret_ref?: { vault: string; key: string } | null;
  /** `ONE_OF`: the way this variable belongs to; empty = its own name. */
  way?: string;
  /** `cli`: the command that signs in on THIS machine; empty for every other kind. */
  login?: string;
  /** `oauth`: the provider whose grant this way is, and the scopes it must cover (store `connection`). */
  provider?: string;
  scopes?: string[];
  /** `cli`: the declared commands, so an edit can save them back. */
  login_spec?: CredentialVarCommand | null;
  check_spec?: CredentialVarCommand | null;
  /** Where a value was found at all. */
  found_in: CredentialValueStore | null;
  /** `wrong-store`: a value exists, but in the other local store; `unreachable`: a remote store
   *  that could not be asked. */
  warning: 'missing' | 'wrong-store' | 'unreachable' | null;
  /** The project credential overriding this user one, if any. */
  shadowed_by: string | null;
}

/** `SignInVerdictSpec`: which sign-in method of a Credential is met; else what the one to offer lacks. */
export interface SignInVerdict {
  method: string;
  met: boolean;
  missing: string[];
  connection?: { provider: string; group?: string; scopes?: string[] } | null;
}

export interface CredentialStatusRow {
  typeid: string;
  name: string;
  title: string;
  description: string;
  /** What it is needed for, in one line, and the full reason. */
  needed_for?: string;
  justification?: string;
  icon_name: string;
  help_url: string;
  setup_wiki: string;
  setup: string;
  scope: CredentialScopeName;
  project_id: string | null;
  /** The environment of the deployment these presences were read for. */
  environment: string;
  /** Where that deployment keeps this credential; `mixed` when its variables are split. */
  value_store: CredentialValueStore;
  lm_provider: string;
  /** `partial`: some values are missing. */
  state: 'connected' | 'partial' | 'missing';
  vars: CredentialVarStatus[];
  /** The ONE_OF way set up on this machine (the credential row's `setup_choice`); empty when none is chosen. */
  setup_choice?: string;
  /** `ONE_OF`: how each way of several variables is offered, by way name (`CredentialSpec.ways`). */
  ways?: Record<string, CredentialWay>;
  /** A Credential with sign-in methods: the method met, else the one to offer and what it lacks. Worked out
   *  by the backend (`satisfied_method`); a screen shows it, never recomputes it. */
  signin?: SignInVerdict | null;
  /** Its sign-in methods, one card each, the recommended one first (`CredentialMethodSpec`). */
  methods?: CredentialMethod[];
  /** The credential declares a `test` (Test runs it; without one, Test asks an agent to write it). */
  has_test?: boolean;
  /** The last test run on this machine; absent = never tested here. */
  test_result?: CredentialTestResult | null;
}

/** One sign-in method of a Credential: values it is given by, or a connection to sign in to. */
export interface CredentialMethod {
  name: string;
  label: string;
  hint: string;
  vars: string[];
  connection?: { provider: string; group?: string; scopes?: string[] } | null;
  recommended: boolean;
}

/** A credential test's answer — value-free. `untested`: it declares no test. */
export interface CredentialTestResult {
  state: 'ok' | 'invalid' | 'error' | 'untested';
  detail: string;
  at: string;
}

/** What `credentials/test` answers: the result, and whether the credential declares a test at all. */
export type CredentialTestAnswer = CredentialTestResult & { has_test: boolean };

export interface DetectedEnvKey {
  key: string;
  line: number;
}

/** A file a scope's env store falls back to: read, never written. */
export interface CredentialEnvFallback {
  path: string;
  /** As the project manifest declares it (`backend/.env`); empty for the person's home file on a named instance. */
  extra_path: string;
  exists: boolean;
  detected: DetectedEnvKey[];
}

export interface CredentialScopeFile {
  scope: CredentialScopeName;
  project_id: string | null;
  /** The environment this env file belongs to. */
  environment: string;
  path: string | null;
  exists: boolean;
  /** A value cannot be written here (a committable `.env.local`, no folder). */
  blocked: boolean;
  block_code: string | null;
  block_reason: string | null;
  detected: DetectedEnvKey[];
  /** The files read after this one, in order — a project's declared `env_files` (development only). */
  fallbacks?: CredentialEnvFallback[];
}

/** A deployment the Credentials screen can show values for. */
export interface CredentialDeployment {
  id: string;
  name: string;
  environment: string;
  this_computer: boolean;
}

/** A `credential.json` that is not read: where it is and why. */
export interface CredentialFileRefused {
  name: string;
  path: string;
  scope: string;
  reason: string;
  /** The file keeps a sign-in as a Credential: Rewrite removes it (the project's own moves to its flow.json). */
  signin?: boolean;
}

export interface CredentialsStatus {
  project_id: string | null;
  /** The deployment this status was read for, and its environment. */
  deployment_id: string;
  environment: string;
  /** Every deployment there is: this computer first. */
  deployments: CredentialDeployment[];
  vault_enabled: boolean;
  credentials: CredentialStatusRow[];
  /** Credential files in scope that are not read, each with a Rewrite (`CredentialFileRefusedSpec`). */
  refused?: CredentialFileRefused[];
  files: CredentialScopeFile[];
  /** The project's vault names (`secret_vaults` in project_manifest.json) — where a teammate's
   *  values are published and fetched. Empty: none. */
  secret_vaults?: string[];
}

/** What a write answers: which credential, and where it lives. */
export interface CredentialSaved {
  typeid: string;
  name: string;
  title: string;
  scope: CredentialScopeName;
  project_id: string | null;
}

/** What deleting a credential did in ONE store. Names only. */
export interface StoreForgotten {
  type: string;
  where: string;
  deleted: string[];
  kept: string[];
  /** Why the store could not be checked; every name counts as kept. */
  error: string;
}

/** One vault of the project: which secret manager holds it, and that manager's config. Never a value. */
export interface SecretVault {
  manager: string;
  config: Record<string, unknown>;
}

/** Where the vault in use was declared: the most specific wins. */
export enum SecretScope {
  ENTITY = 'entity',
  PROJECT = 'project',
  GLOBAL = 'global',
}

/** One vault as the server describes it (`ActiveVaultSpec`, `flow_sdk/secrets/active.py`). Never a value. */
export interface ActiveVault {
  scope: SecretScope;
  name: string;
  vault: SecretVault;
  manager_title: string;
  /** The manager's icon tag (`brands.1password`); "" when it has none or is unknown here. */
  icon: string;
  /** The manager's command line when it is not on this computer, else "". */
  missing_tool: string;
  /** This computer has the manager's command line. */
  usable: boolean;
  /** Its access on this computer as last answered; null: nobody asked yet (`vaultAccess` asks). */
  access: VaultAccessState | null;
  /** A project vault: it is the project's default. */
  is_default: boolean;
  /** The person chose it for this project on this computer; it wins over every other scope. */
  picked?: boolean;
}

/** A vault was opened or sealed, or which vaults there are changed (`CHANGED_TAG`, `flow_sdk/secrets/access.py`). */
export const SECRETS_CHANGED_TAG = 'secrets.changed';

/** Whether this computer can read a vault right now (`VaultAccess`, `flow_sdk/schema/data_spec/secret_vault_spec.py`). */
export enum VaultAccess {
  OPEN = 'open',
  SEALED = 'sealed',
  NOT_INSTALLED = 'not_installed',
  /** The manager has no status of its own: only a read tells. */
  UNKNOWN = 'unknown',
}

/** Why the last open of a vault did not work (`OpenFailure`); `NONE` (`''`) when none failed. */
export enum OpenFailure {
  NONE = '',
  DISMISSED = 'dismissed',
  TIMED_OUT = 'timed_out',
  OTHER = 'other',
}

/** Why a vault-has check answered no (`VaultKeyAnswer`); `HELD` (`''`) when the vault holds the key. */
export enum VaultKeyAnswer {
  HELD = '',
  NOT_FOUND = 'not_found',
  NOT_SIGNED_IN = 'not_signed_in',
  UNKNOWN_VAULT = 'unknown_vault',
  NO_KEY = 'no_key',
}

/** What `vaultHas` answers: whether the vault holds the key, and why not when it does not. */
export interface VaultKeyCheck {
  vault: string;
  key: string;
  found: boolean;
  reason: VaultKeyAnswer;
  detail: string;
}

/** A vault's access on this computer and what can be done about it (`VaultAccessSpec`). */
export interface VaultAccessState {
  state: VaultAccess;
  can_open: boolean;
  can_close: boolean;
  /** Why an open or a close did not work. */
  detail: string;
  /** An open runs: the person is being asked, in the manager's app or in a browser. */
  waiting: boolean;
  /** Why the last open did not work, until the next one or until it is open. */
  failure: OpenFailure;
  /** The signed-in account may not read this vault. */
  denied: boolean;
  /** Who is signed in, when the manager's cloud says it. */
  account: string;
  /** How many running sessions were refused a value since it was last open. */
  sessions: number;
}

/** What is asked of a vault's access (`AccessChange`); '' only asks where it stands. */
export type VaultAccessChange = '' | 'open' | 'close' | 'cancel';

/** A vault by where it was declared: a project's by name, or this instance's (`SecretScope.GLOBAL`). */
export interface VaultRef {
  name: string;
  scope: SecretScope;
}

/** The project's vaults as the server lists them. */
export interface SecretVaultList {
  vaults: Record<string, SecretVault>;
  /** Each vault described, the default first. */
  rows: ActiveVault[];
  /** This instance's vault, used where a project names none. */
  global: ActiveVault | null;
  /** The vault in use for the project: its default, else the global one. */
  active: ActiveVault | null;
}

/** A secret manager installed here (its `secret_manager.json`). */
export interface SecretManagerInfo {
  name: string;
  title: string;
  icon: string;
  description: string;
  config_fields: { name: string; label: string; required: boolean }[];
  install: Record<string, string>;
  login: Record<string, string>;
  check: string;
  grant: string;
  /** Whose account signs in ("Google"), when that is not the title. */
  vendor?: string;
  /** How long an open vault lasts unused before the manager locks it by itself; 0: it does not. */
  idle_seconds?: number;
  /** The vault config field a person may change afterwards from the discovered choices. */
  choice_field?: string;
  /** The cloud whose projects this manager lists (`gcp`), and whose sign-in opens its vaults. */
  cloud_provider?: string;
}

/** One thing a manager checked on this computer (`DiscoveryCheckSpec`). */
export interface DiscoveryCheck {
  id: string;
  label: string;
  state: 'ok' | 'missing' | 'signed_out' | 'failed' | 'pending';
  detail: string;
}

/** A place a vault could point at (a 1Password vault, a cloud project). */
export interface DiscoveryChoice {
  value: string;
  label: string;
  detail: string;
}

/** What a manager found and proposes (`ManagerDiscoverySpec`); `needs` empty = ready to save. */
export interface ManagerDiscovery {
  checks: DiscoveryCheck[];
  needs: '' | 'install' | 'sign_in' | 'pick';
  name: string;
  config: Record<string, string>;
  choices: DiscoveryChoice[];
  links_cloud: CloudProvider | '';
  pick_label: string;
  detail: string;
}

export type CloudProvider = 'gcp' | 'aws' | 'azure';

/** A project's cloud project (`CloudLinkSpec`). */
export interface CloudLink {
  provider: CloudProvider;
  project_id: string;
}

/** The project's link, this machine's default, and the one in use. */
export interface CloudLinkState {
  link: CloudLink | null;
  default: CloudLink | null;
  effective: CloudLink | null;
}

/** What `publish` copied into a vault — names only. `not_here`: no value on this computer. */
export interface SecretPublishResult {
  published: string[];
  not_here: string[];
  vault: string;
}

/** What `fetch` brought from the vaults — names only. `missing`: no ref or no value in the vault;
 *  `denied`: vaults this person may not read. */
/** One step of a vault's setup wizard, as it ended. */
export interface VaultSetupStep {
  id: string;
  label: string;
  state: 'done' | 'already_done' | 'failed' | 'not_reached';
  detail: string;
}

/** What `vault-setup` answers: whether the vault is readable here now, and each step. */
export interface VaultSetupResult {
  vault: string;
  ready: boolean;
  reason: string;
  steps: VaultSetupStep[];
}

export interface SecretFetchResult {
  fetched: string[];
  missing: string[];
  denied: string[];
  vaults: string[];
  /** Fetched from a share in a conversation: the credential's test, run here right after (the sender sees it). */
  test?: CredentialTestState;
}

/** A credential test's state, as a receiver reports it to the sender — never its detail. */
export type CredentialTestState = CredentialTestResult['state'];

/** Whether a vault is reachable from this computer. */

/** What "use mine" copied into a deployment's store, and what this computer does not hold. Names only. */
export interface UseMineResult {
  copied: string[];
  not_here: string[];
  /** LLM provider keys, never copied: a deployment is hub-funded. */
  hub_funded: string[];
}

/** A credential is removed only when no store still holds one of its values. */
export interface CredentialDeleted {
  removed: boolean;
  deleted: string[];
  kept: string[];
  stores: StoreForgotten[];
}

export interface CredentialManifestVar {
  label?: string;
  hint?: string;
  placeholder?: string;
  required?: CredentialRequirement;
  kind?: CredentialVarKind;
  /** `cli` only. */
  login?: CredentialVarCommand | null;
  check?: CredentialVarCommand | null;
  pattern?: string;
  advanced?: boolean;
  account_key?: boolean;
  secret?: boolean;
  help_url?: string;
  way?: string;
}

export interface CredentialManifestInput {
  name: string;
  title?: string;
  description?: string;
  needed_for?: string;
  justification?: string;
  icon_name?: string;
  help_url?: string;
  setup_wiki?: string;
  /** How an agent obtains and stores the values. Required when saving. */
  setup?: string;
  lm_provider?: string;
  vars: Record<string, CredentialManifestVar>;
  ways?: Record<string, CredentialWay>;
}

export interface SaveCredentialRequest {
  /** Match a variable to its credential/template, creating or extending it as needed. */
  auto_declare?: boolean;
  /** Required to create; ignored on update, which keeps the credential's scope. */
  scope?: CredentialScopeName;
  project_id?: string | null;
  /** Present to update an existing credential. */
  typeid?: string;
  manifest: CredentialManifestInput;
  /** Written before the credential is created; empty values are skipped. */
  values?: Record<string, string>;
  /** The deployment `values` are written at; this computer when omitted. */
  deployment_id?: string;
  /** Make that deployment keep this credential's variables in this store first. */
  store?: LocalValueStore;
}

export const EMPTY_CREDENTIALS_STATUS: CredentialsStatus = Object.freeze({
  project_id: null,
  deployment_id: '',
  environment: DEFAULT_CREDENTIAL_ENVIRONMENT,
  deployments: [],
  vault_enabled: false,
  credentials: [],
  files: [],
});

export class CredentialsService {
  constructor(private readonly node: { type: string; id: string }) {}

  private action(subpath: string, method: 'GET' | 'POST'): ActionInfo {
    const action = new ActionInfo('credentials', this.node.type, this.node.id, method);
    action.subpath = subpath;
    return action;
  }

  /** Every credential the user and (when given) the project declare, plus what
   *  each scope's env file holds — all read at one deployment (default: this computer). */
  async status(projectId?: string | null, deploymentId?: string | null): Promise<CredentialsStatus> {
    // The hub has no `@local` node, no home folder and no vault of this machine.
    if (isHubOnly()) return EMPTY_CREDENTIALS_STATUS;
    const action = this.action('status', 'GET');
    const query: Record<string, string> = {};
    if (projectId) query.project_id = projectId;
    if (deploymentId) query.deployment_id = deploymentId;
    if (Object.keys(query).length) action.queryParameters = query;
    return (await dataManager.callAction<unknown, CredentialsStatus>(action)) ?? EMPTY_CREDENTIALS_STATUS;
  }

  /** Create or update a credential, writing any values first. */
  async save(request: SaveCredentialRequest): Promise<CredentialSaved> {
    const action = this.action('save', 'POST');
    action.bodyParameters = { ...request };
    return dataManager.callAction<unknown, CredentialSaved>(action);
  }

  /** Fill a credential's values BY NAME, declaring it from its shipped template when this
   *  instance holds none yet (`flow credentials set`). The one call that does not need to
   *  know whether the declaration exists. */
  async setByName(
    name: string,
    values: Record<string, string>,
    projectId: string | null = null,
    deploymentId: string | null = null,
  ): Promise<CredentialSaved> {
    const action = this.action('set', 'POST');
    action.bodyParameters = {
      name,
      values,
      ...(projectId ? { project_id: projectId } : {}),
      ...(deploymentId ? { deployment_id: deploymentId } : {}),
    };
    return dataManager.callAction<unknown, CredentialSaved>(action);
  }

  /** Set or rotate the values one deployment (default: this computer) reads. Empty values are
   *  skipped, never cleared. */
  async setValues(typeid: string, values: Record<string, string>, deploymentId?: string | null): Promise<CredentialSaved> {
    const action = this.action('values', 'POST');
    action.bodyParameters = deploymentId ? { typeid, values, deployment_id: deploymentId } : { typeid, values };
    return dataManager.callAction<unknown, CredentialSaved>(action);
  }

  /** Write a refused `credential.json` as it is written today; its variables and values are untouched. */
  async rewrite(name: string, projectId?: string | null): Promise<CredentialFileRefused> {
    const action = this.action('rewrite', 'POST');
    action.bodyParameters = { name, project_id: projectId ?? null };
    return dataManager.callAction<unknown, CredentialFileRefused>(action);
  }

  /** Copy this computer's values into a deployment's store — for a cloud deployment the hub, which
   *  places them on its machine. `names` omitted: every value it lacks. Names come back, never a value. */
  async useMine(deploymentId: string, names?: string[]): Promise<UseMineResult> {
    const action = this.action('use-mine', 'POST');
    action.bodyParameters = { deployment_id: deploymentId, names: names?.length ? names : null };
    const res = await dataManager.callAction<unknown, Partial<UseMineResult>>(action);
    return { copied: res?.copied ?? [], not_here: res?.not_here ?? [], hub_funded: res?.hub_funded ?? [] };
  }

  // ── the project's vaults: values between people. A refusal carries `error_code`:
  //    `no_vault`, `unknown_vault`, `needs_connection` or `denied`. ──

  /** The secret managers this Flowpad can use. */
  async listManagers(): Promise<SecretManagerInfo[]> {
    const res = await dataManager.callAction<unknown, { managers?: SecretManagerInfo[] }>(this.action('managers', 'GET'));
    return res?.managers ?? [];
  }

  /** What `manager` finds on this computer and the vault it proposes for the project (none: the global vault).
   *  Null: the manager cannot set itself up, and its config form is shown. May ask in the manager's app. */
  async discoverManager(manager: string, projectId?: string | null): Promise<ManagerDiscovery | null> {
    const action = this.action(`managers/${manager}/discover`, 'GET');
    action.queryParameters = { project_id: projectId ?? '' };
    const res = await dataManager.callAction<unknown, { discovery?: ManagerDiscovery | null }>(action);
    return res?.discovery ?? null;
  }

  /** Sign this computer in to `manager` (its app or browser asks); `detail` says why not. */
  async signInManager(manager: string): Promise<{ ok: boolean; detail: string }> {
    const res = await dataManager.callAction<unknown, { ok?: boolean; detail?: string }>(this.action(`managers/${manager}/sign-in`, 'POST'));
    return { ok: !!res?.ok, detail: res?.detail ?? '' };
  }

  /** Install `manager`'s command line on this computer. */
  async installManager(manager: string): Promise<{ ok: boolean; detail: string }> {
    const res = await dataManager.callAction<unknown, { ok?: boolean; detail?: string }>(this.action(`managers/${manager}/install`, 'POST'));
    return { ok: !!res?.ok, detail: res?.detail ?? '' };
  }

  /** The project's cloud project, this machine's default, and the one in use. */
  async cloudLink(projectId: string): Promise<CloudLinkState> {
    const action = this.action('cloud-link', 'GET');
    action.queryParameters = { project_id: projectId };
    return this.asCloudLink(await dataManager.callAction<unknown, Partial<CloudLinkState>>(action));
  }

  /** Link the project to a cloud project (null unlinks); `asDefault` also makes it this machine's default. */
  async setCloudLink(projectId: string, link: CloudLink | null, asDefault = false): Promise<CloudLinkState> {
    const action = this.action('cloud-link', 'POST');
    action.bodyParameters = { project_id: projectId, link, as_default: asDefault };
    return this.asCloudLink(await dataManager.callAction<unknown, Partial<CloudLinkState>>(action));
  }

  private asCloudLink(res: Partial<CloudLinkState> | null | undefined): CloudLinkState {
    return { link: res?.link ?? null, default: res?.default ?? null, effective: res?.effective ?? null };
  }

  /** `provider`'s projects, checked the way adding its vault is (CLI, sign-in, then the projects as
   *  `choices`); null when no manager lists `provider`. */
  async cloudProjects(provider: CloudProvider): Promise<ManagerDiscovery | null> {
    const res = await dataManager.callAction<unknown, { discovery?: ManagerDiscovery | null }>(
      this.action(`cloud/${provider}/projects`, 'GET'),
    );
    return res?.discovery ?? null;
  }

  /** The project's vaults described, this instance's global one and the one in use, each with its `access` as last
   *  answered. Runs no manager, so it never raises an unlock prompt. */
  async vaultList(projectId: string): Promise<SecretVaultList> {
    const action = this.action('vaults', 'GET');
    action.queryParameters = { project_id: projectId };
    return this.asVaultList(await dataManager.callAction<unknown, Partial<SecretVaultList>>(action));
  }

  /** Call `handler` whenever `vaultList` must be read again, whoever made the change: the backend said so, or the
   *  connection came back (an event missed, or a restarted backend that has asked no manager yet). */
  onVaultsChanged(handler: () => void): () => void {
    return this.onNews(SECRETS_CHANGED_TAG, handler);
  }

  /** The same for a cloud account's `access`. */
  onCloudsChanged(handler: () => void): () => void {
    return this.onNews(CLOUD_DRIVER_CHANGED_TAG, handler);
  }

  private onNews(tag: string, handler: () => void): () => void {
    const off = EventBus.on(tag, handler);
    connectionManager.on('on_reconnected', handler);
    return () => {
      off();
      connectionManager.off('on_reconnected', handler);
    };
  }

  private asVaultList(res: Partial<SecretVaultList> | null | undefined): SecretVaultList {
    return { vaults: res?.vaults ?? {}, rows: res?.rows ?? [], global: res?.global ?? null, active: res?.active ?? null };
  }

  /** Name (or, with null, clear) this instance's vault — the one used where a project names none. */
  async setGlobalVault(vault: SecretVault | null): Promise<ActiveVault | null> {
    const action = this.action('vault-global', 'POST');
    action.bodyParameters = { spec: vault };
    return (await dataManager.callAction<unknown, { global?: ActiveVault | null }>(action))?.global ?? null;
  }

  /** The vault `target` (a typeid; default: the project) uses — entity, else project, else this instance's —
   *  with its manager's own instructions. `active` is null when nothing names one. */
  async activeVault(projectId?: string | null, target?: string | null): Promise<{ active: ActiveVault | null; instructions: string }> {
    const action = this.action('active', 'GET');
    action.queryParameters = { ...(projectId ? { project_id: projectId } : {}), ...(target ? { target } : {}) };
    const res = await dataManager.callAction<unknown, { active?: ActiveVault | null; instructions?: string }>(action);
    return { active: res?.active ?? null, instructions: res?.instructions ?? '' };
  }

  /** Make `name` the project's default vault ("" clears it). */
  async setDefaultVault(projectId: string, name: string): Promise<SecretVaultList> {
    const action = this.action('vault-default', 'POST');
    action.bodyParameters = { project_id: projectId, name };
    return this.asVaultList(await dataManager.callAction<unknown, Partial<SecretVaultList>>(action));
  }

  /** The person's own vault for the project on this computer: a project vault's name, `global`, or ""
   *  to go back to the project's default. Saved on this instance, never in the project. */
  async setVaultPick(projectId: string, name: string): Promise<SecretVaultList> {
    const action = this.action('vault-pick', 'POST');
    action.bodyParameters = { project_id: projectId, name };
    return this.asVaultList(await dataManager.callAction<unknown, Partial<SecretVaultList>>(action));
  }

  /** Where the vault opens in its manager's own screen; "" when that manager has none. */
  async vaultLink(projectId: string, vault: VaultRef): Promise<string> {
    const action = this.action('vault-link', 'POST');
    action.bodyParameters = { project_id: projectId, vault: vault.name, scope: vault.scope };
    return (await dataManager.callAction<unknown, { url?: string }>(action))?.url ?? '';
  }

  /** The vault's access on this computer: as it is (asks nothing of the person), or after `change` — `open`
   *  runs the manager's sign-in, which may ask the person in its own app or browser; `close` locks it; `cancel` stops
   *  an open that runs. */
  async vaultAccess(projectId: string, vault: VaultRef, change: VaultAccessChange = ''): Promise<VaultAccessState> {
    const action = this.action('vault-access', 'POST');
    action.bodyParameters = { project_id: projectId, vault: vault.name, scope: vault.scope, change };
    const res = await dataManager.callAction<unknown, Partial<VaultAccessState>>(action);
    return {
      state: res?.state ?? VaultAccess.UNKNOWN,
      can_open: !!res?.can_open,
      can_close: !!res?.can_close,
      detail: res?.detail ?? '',
      waiting: !!res?.waiting,
      failure: res?.failure ?? OpenFailure.NONE,
      denied: !!res?.denied,
      account: res?.account ?? '',
      sessions: res?.sessions ?? 0,
    };
  }

  /** Add or replace the project's vault `name`; answers every vault. */
  async addVault(projectId: string, name: string, vault: SecretVault): Promise<Record<string, SecretVault>> {
    return this.vaultWrite('vault-set', { project_id: projectId, name, spec: vault });
  }

  /** Forget the project's vault `name` (the manager keeps its secrets); answers every vault left. */
  async removeVault(projectId: string, name: string): Promise<Record<string, SecretVault>> {
    return this.vaultWrite('vault-remove', { project_id: projectId, name });
  }

  private async vaultWrite(verb: string, body: Record<string, unknown>): Promise<Record<string, SecretVault>> {
    const action = this.action(verb, 'POST');
    action.bodyParameters = body;
    const res = await dataManager.callAction<unknown, { vaults?: Record<string, SecretVault> }>(action);
    return res?.vaults ?? {};
  }

  /** Copy this computer's values of credential `name` into `vault`, recording each variable's
   *  `secret_ref` in its credential.json. Names come back, never a value. */
  async publish(name: string, projectId: string, vault: string): Promise<SecretPublishResult> {
    const action = this.action('publish', 'POST');
    action.bodyParameters = { name, project_id: projectId, vault };
    const res = await dataManager.callAction<unknown, Partial<SecretPublishResult>>(action);
    return { published: res?.published ?? [], not_here: res?.not_here ?? [], vault: res?.vault ?? vault };
  }

  /** Fetch credential `name`'s values from the vaults its refs name into this computer's store. */
  async fetch(name: string, projectId: string, conversationId?: string | null): Promise<SecretFetchResult> {
    const action = this.action('fetch', 'POST');
    action.bodyParameters = { name, project_id: projectId, conversation_id: conversationId ?? undefined };
    const res = await dataManager.callAction<unknown, Partial<SecretFetchResult>>(action);
    return {
      fetched: res?.fetched ?? [],
      missing: res?.missing ?? [],
      denied: res?.denied ?? [],
      vaults: res?.vaults ?? [],
      test: res?.test,
    };
  }

  /** Does `vault` hold `key`? A pure check: no value is read back; `reason` (`VaultKeyAnswer`) says why the answer is no. */
  async vaultHas(projectId: string, vault: string, key: string): Promise<VaultKeyCheck> {
    const action = this.action('vault-has', 'POST');
    action.bodyParameters = { project_id: projectId, vault, key };
    const res = await dataManager.callAction<unknown, Partial<VaultKeyCheck>>(action);
    return { vault, key, found: !!res?.found, reason: res?.reason ?? VaultKeyAnswer.HELD, detail: res?.detail ?? '' };
  }

  /** Run `vault`'s secret-manager setup wizard on this computer: install its CLI, sign in, check the vault. */
  async vaultSetup(projectId: string, vault: string): Promise<VaultSetupResult> {
    const action = this.action('vault-setup', 'POST');
    action.bodyParameters = { project_id: projectId, vault };
    const res = await dataManager.callAction<unknown, Partial<VaultSetupResult>>(action);
    return { vault: res?.vault ?? vault, ready: !!res?.ready, reason: res?.reason ?? '', steps: res?.steps ?? [] };
  }

  /** Run credential `name`'s `test` with this computer's values; `untested` when it declares none. */
  async test(name: string, projectId: string): Promise<CredentialTestAnswer> {
    const action = this.action('test', 'POST');
    action.bodyParameters = { name, project_id: projectId };
    const res = await dataManager.callAction<unknown, Partial<CredentialTestAnswer>>(action);
    return { has_test: !!res?.has_test, state: res?.state ?? 'error', detail: res?.detail ?? '', at: res?.at ?? '' };
  }

  /** Give `email` read access to `vault` through its manager's own sharing. */
  async grant(projectId: string, vault: string, email: string): Promise<{ vault: string; email: string }> {
    const action = this.action('grant', 'POST');
    action.bodyParameters = { project_id: projectId, vault, email };
    const res = await dataManager.callAction<unknown, Partial<{ vault: string; email: string }>>(action);
    return { vault: res?.vault ?? vault, email: res?.email ?? email };
  }

  /** Remove a credential and its values from every store. `removed` is false, and the
   *  credential stays, when a store still holds a value (`kept`) or could not be reached. */
  async remove(typeid: string): Promise<CredentialDeleted> {
    const action = this.action('delete', 'POST');
    action.bodyParameters = { typeid };
    const res = await dataManager.callAction<unknown, Partial<CredentialDeleted>>(action);
    return { removed: !!res?.removed, deleted: res?.deleted ?? [], kept: res?.kept ?? [], stores: res?.stores ?? [] };
  }

  // ── secured transfer (flow_sdk/secrets/sealed_transfer.py) — names only, never a value ──

  /** Seal `typeid`'s values for the conversation's members (all others when `recipients` is empty) and post them. */
  async sealedSeal(typeid: string, conversationId: string, recipients: string[] = []): Promise<SealedSealResult> {
    const action = this.action('sealed/seal', 'POST');
    action.bodyParameters = { typeid, conversation_id: conversationId, recipients };
    return (await dataManager.callAction<unknown, SealedSealResult>(action)) as SealedSealResult;
  }

  /** Which members of the conversation can receive values here: `{user_id: 'ok' | 'no_key'}`. */
  async sealedReceivers(conversationId: string): Promise<Record<string, 'ok' | 'no_key'>> {
    const action = this.action('sealed/receivers', 'GET');
    action.queryParameters = { conversation_id: conversationId };
    return ((await dataManager.callAction<unknown, Record<string, 'ok' | 'no_key'>>(action)) ?? {}) as Record<string, 'ok' | 'no_key'>;
  }

  /** The conversation's secured transfers in ONE read: this device's cards and the sender's transfers. */
  async sealedState(
    conversationId: string,
    { signal }: { signal?: AbortSignal } = {},
  ): Promise<{ incoming: SealedCard[]; sent: SealedSent[] }> {
    const action = this.action('sealed/state', 'GET');
    action.queryParameters = { conversation_id: conversationId };
    if (signal) action.abortSignal = signal;
    const res = await dataManager.callAction<unknown, { incoming?: SealedCard[]; sent?: SealedSent[] }>(action);
    return { incoming: res?.incoming ?? [], sent: res?.sent ?? [] };
  }

  /** This device's cards in the conversation — what was sealed for it, names only. */
  async sealedIncoming(conversationId: string): Promise<SealedCard[]> {
    const action = this.action('sealed/incoming', 'GET');
    action.queryParameters = { conversation_id: conversationId };
    return ((await dataManager.callAction<unknown, SealedCard[]>(action)) ?? []) as SealedCard[];
  }

  /** The sender's record of a share whose values went to a vault, so each receiver's Fetch reports back. */
  async sealedTrack(typeid: string, conversationId: string): Promise<void> {
    const action = this.action('sealed/track', 'POST');
    action.bodyParameters = { typeid, conversation_id: conversationId };
    await dataManager.callAction(action);
  }

  /** The sender's transfers in the conversation, and who filled / declined / is pending. */
  async sealedSent(conversationId: string): Promise<SealedSent[]> {
    const action = this.action('sealed/sent', 'GET');
    action.queryParameters = { conversation_id: conversationId };
    return ((await dataManager.callAction<unknown, SealedSent[]>(action)) ?? []) as SealedSent[];
  }

  /**
   * Fill a sealed value in. A typed key (no credential behind it) is saved in `place` — a project id or
   * `'personal'`; `replace` overwrites a value already there.
   */
  async sealedFill(
    conversationId: string,
    messageId: string,
    { projectId, place, replace }: { projectId?: string | null; place?: string; replace?: boolean } = {},
  ): Promise<{ filled: string[]; credential: string }> {
    const action = this.action('sealed/fill', 'POST');
    action.bodyParameters = {
      conversation_id: conversationId,
      message_id: messageId,
      ...(projectId ? { project_id: projectId } : {}),
      ...(place ? { place, replace: !!replace } : {}),
    };
    return (await dataManager.callAction<unknown, { filled: string[]; credential: string }>(action)) as { filled: string[]; credential: string };
  }

  /** Seal a typed name + key for the conversation's members — no credential needed on this machine. */
  async sealedSend(conversationId: string, name: string, value: string): Promise<{ sealed_for: string[]; no_key: string[] }> {
    const action = this.action('sealed/send', 'POST');
    action.bodyParameters = { conversation_id: conversationId, name, value };
    return (await dataManager.callAction<unknown, { sealed_for: string[]; no_key: string[] }>(action)) as { sealed_for: string[]; no_key: string[] };
  }

  /** "Get the secret": publish this install's key and ask the sender's Flowpad for values promised before it could receive. */
  async sealedGet(conversationId: string, transferId: string): Promise<void> {
    const action = this.action('sealed/get', 'POST');
    action.bodyParameters = { conversation_id: conversationId, transfer_id: transferId };
    await dataManager.callAction<unknown, unknown>(action);
  }

  async sealedDecline(conversationId: string, messageId: string): Promise<void> {
    const action = this.action('sealed/decline', 'POST');
    action.bodyParameters = { conversation_id: conversationId, message_id: messageId };
    await dataManager.callAction<unknown, unknown>(action);
  }

}

export interface SealedSealResult {
  transfer_id: string | null;
  sealed_for: string[];
  /** Members with no key yet: promised — they get the values after opening the message in Flowpad. */
  later?: string[];
  cannot_receive: string[];
  variables: string[];
}

export interface SealedCard {
  message_id: string;
  transfer_id: string;
  sender_id?: string;
  sender_name?: string;
  expires_at: string;
  /** `pending` | `filled` | `declined` | an error code (`expired`, `bad_signature`, `key_gone`, …). */
  state: string;
  credential_name?: string;
  credential_title?: string;
  variables?: string[];
  /** A key typed into the send form: no credential behind it — the receiver picks where to save it. */
  typed?: boolean;
  error?: string;
  /** Once filled: the credential's test, run on this machine right after. */
  test?: CredentialTestState;
}

export interface SealedSent {
  message_id: string;
  transfer_id: string;
  expires_at: string | null;
  /** Per receiver: `filled` = the values landed there (delivered). */
  recipients: Record<string, 'pending' | 'filled' | 'declined'>;
  /** Per receiver whose Flowpad ran the credential's test after the values landed. */
  tests?: Record<string, { state: CredentialTestState; at: string }>;
  /** `secured` (sealed to their device) or `vault` (they fetch from the secret manager). */
  route?: 'secured' | 'vault';
  expired: boolean;
}

/** Ready-to-use singleton wired to the local compute node. */
export const credentialsService = new CredentialsService({ type: 'compute_node', id: '@local' });
