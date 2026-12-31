import { APIEntity, dataManager, isNonEmptyString, registerEntity } from '../APIEntity';
import { ActionInfo } from '../models/ActionInfo';
import { EntityEnv, EnvVarType } from '../models/env_var';
import { ExpressionNode, QueryFilter, QueryRequest } from '../FlowSync/query';
import type { CloudDeployProvider } from './agent';
import type { IEntity, EntityMerge } from '../IEntity';
import { listOnHub } from './hub-list';
import { DockPointerData } from '../models/DockPointer';
import { normalizeKind } from '../models/Kind';
import { isTypeId, TypeId } from '../models/TypeId';
import { ViewType } from '../utils/ui/view-types';
import { WorldViewProjection } from '../worldview/projection';
import { DEFAULT_CREDENTIAL_ENVIRONMENT } from '../services/credentials-service';
import {
  type EndpointSubkind,
  type HealthCheck,
  type HealthState,
  type IServiceEndpoint,
  ServiceEndpoint,
  type ServiceBackend,
  type ServiceProtocol,
  worstHealth,
} from './service-endpoint';

/** How a deployment's main agent answers people. `Private`: a template, one placement per person.
 *  `Public`: invite boxes, never named by a request. */
export enum AgentMode {
  Shared = 'shared',
  Private = 'private',
  Public = 'public',
}

export type ArtifactLinkSource = 'manual' | 'gcp_label';
export type DeploymentSyncState = 'current' | 'stale' | 'partial' | 'error';
export type DeploymentObservationKind = 'cost' | 'size' | 'activity';
export type ObservationCoverage = 'available' | 'unavailable' | 'unattributed' | 'stale';

/** Who a box logs in as for a deployment: nobody, its main agent, an identity of this placement alone, or its owner. */
export type DeploymentIdentity = 'none' | 'agent' | 'deployment' | 'user';

/** What a deployment's source names: a tag, a release, or a commit (the default, the project's HEAD). */
export type DeploymentSourceKind = 'tag' | 'release' | 'commit';

/** The main agent's launch overrides on one deployment — `PLACE_OVERRIDABLE_FIELDS` in the backend. */
export const MAIN_AGENT_OVERRIDE_FIELDS = ['worker_type', 'model', 'provider', 'permission_mode', 'effort', 'mcp_servers'] as const;
export type MainAgentOverrideField = (typeof MAIN_AGENT_OVERRIDE_FIELDS)[number];
export type MainAgentOverrides = Partial<Record<Exclude<MainAgentOverrideField, 'mcp_servers'>, string | null>> & {
  mcp_servers?: string[] | null;
};

/**
 * Providers that place a resource on a ComputeNode, so `origin.external_id`
 * names that node. An inventoried `gcp` resource is not node-backed — its
 * `external_id` is the provider's own resource name.
 */
export const NODE_PROVIDERS: ReadonlySet<string> = new Set([
  'local',
  'local_machine',
  'e2b',
  'docker',
  'gcp_vm',
  'user_machine',
]);

/** Provider-normalized signal; unavailable data is represented explicitly, never as zero. */
export interface DeploymentObservation {
  metric: string;
  coverage: ObservationCoverage;
  value?: number | null;
  unit?: string | null;
  observed_at: string;
  window_start?: string | null;
  window_end?: string | null;
  source: string;
}

/** Provider-neutral placement coordinates. */
export interface DeploymentTarget {
  provider: string;
  scope: string;
  location?: string | null;
}

/**
 * Where this record's truth lives — the cloud resource being placed.
 *
 * Not a `CloudOrigin` (a record identity has a key from birth): a placement exists
 * before it is placed, so `external_id` stays empty until a node is allocated. Twin of
 * `PlacementOrigin` in `flow_sdk/builtin/deployment.py`. `external_id` is the ComputeNode
 * typeid for a node-backed placement, or the provider's own resource name for an
 * inventoried one.
 */
export interface PlacementOrigin {
  kind: string;
  provider: string;
  external_id: string;
  url?: string;
}

/** `status.provider_state` while missing tools are installed on a person's own machine (`installOnMachine`). */
export enum MachineInstallState {
  Installing = 'installing',
  Installed = 'installed',
  Failed = 'install_failed',
}

export interface DeploymentStatus {
  sync_state: DeploymentSyncState;
  provider_state?: string | null;
  observed_at?: string | null;
  message?: string | null;
}

/** One service a deployment declares it exposes. Twin of `EndpointDeclaration`. */
export interface EndpointDeclaration {
  name: string;
  subkind: EndpointSubkind;
  protocol: ServiceProtocol;
  backend?: ServiceBackend | null;
  check?: HealthCheck | null;
}

/** An update asked for and not finished. Twin of `PendingUpgradeSpec`. */
export interface PendingUpgrade {
  /** Names this one upgrade, for `update({ now: true, sendId })`. */
  send_id: string;
  commit: string;
  /** Null while the machine's Flowpad is too old to keep versions: it is updated first. */
  version: { number: number; commit: string } | null;
  /** Waits only for the answer being given, not for ten quiet minutes. */
  now: boolean;
  asked_at: string;
  /** Set once the version is being changed. */
  started_at: string | null;
}

/** What this computer's copy of the project has that the machine does not run. Twin of `LocalVersionSpec`. */
export interface LocalVersion {
  /** This computer's commit; empty when the project is not a git checkout. */
  commit: string;
  /** Commits the machine lacks; null when this computer cannot tell. */
  newer: number | null;
  /** Changed files no commit holds, and commits the project's own remote lacks: a publish refuses either. */
  uncommitted: number;
  unpushed: number;
}

export interface IDeployment extends Omit<IEntity, 'status'> {
  name: string;
  /** Every service this deployment declares it exposes; its endpoint rows serve the declaration. */
  exposes?: EndpointDeclaration[];
  /** Who the box logs in as for this placement. What it places is its PARENT — the project. */
  identity?: DeploymentIdentity;
  /** The agent (`agent-<uuid>`) that answers every call on this box; null = no agent (web only). */
  main_agent_id?: string | null;
  main_agent_overrides?: MainAgentOverrides;
  source_kind?: DeploymentSourceKind;
  /** The tag / release name, or the commit, this deployment follows. */
  source_ref?: string | null;
  artifact_id?: string | null;
  artifact_link_source?: ArtifactLinkSource | null;
  target: DeploymentTarget;
  origin?: PlacementOrigin | null;
  status: DeploymentStatus;
  provider_labels: Record<string, string>;
  observations: Partial<Record<DeploymentObservationKind, DeploymentObservation>>;
  source_revision?: string | null;
  /** The number its machine gave the version it runs, counted per machine; null until its first upgrade. */
  source_version?: number | null;
  pending_upgrade?: PendingUpgrade | null;
  project_id?: string | null;
  /** Credential environment: `development` (this computer) or a named one (`production`, `staging`, …). */
  environment?: string;
  llm_endpoint_typeid?: string;
  /** `private`: a template; each person who talks to the agent gets their own placement of it. */
  agent_mode?: AgentMode;
  channels?: string[];
  idle_pause_seconds?: number | null;
  /** On a person's placement: the private template it was made from, and whose it is. */
  template_deployment_id?: string | null;
  person_key?: string | null;
  /** Declared command-line tools the machine lacks, by name: why, and what to do. Known on that machine only. */
  tool_problems?: Record<string, string>;
}

// `implements IDeployment` only checks the class; it contributes no members, so every
// field declared solely on IDeployment read as "does not exist". deepAssign populates
// them from the wire — this merge makes them part of the class type.
// eslint-disable-next-line @typescript-eslint/no-empty-object-type
export interface Deployment extends EntityMerge<IDeployment> {}

/** One thing that happened on a deployment — mirror of `deployment.timeline_event`. */
export interface TimelineEvent {
  at: string;
  kind: 'message_in' | 'reply_sent' | 'turn_started' | 'turn_failed' | 'refused';
  who: string;
  text: string;
  channel: string;
  data_source_id: string;
  process_id: string;
  conversation_id: string;
  message_id: string;
}

/** A page of a deployment's timeline, newest first — mirror of `deployment.timeline`. */
export interface DeploymentTimeline {
  deployment_id: string;
  events: TimelineEvent[];
  before: string | null;
}

/**
 * One conversation a deployment holds — a chat, a mail thread, a whole phone call — mirror of
 * `deployment.thread`. `status`: `live` (a call is on the line), `working` (the agent is mid-turn),
 * `ended` (a call that is over), `idle`.
 */
export interface DeploymentThread {
  conversation_id: string;
  title: string;
  who: string;
  channel: string;
  data_source_id: string;
  process_id: string;
  status: 'live' | 'working' | 'ended' | 'idle';
  started_at: string | null;
  last_at: string | null;
  last_text: string;
  messages: number;
  turns: number;
}

/** A local deployment's process — mirror of `deployment.process`: the file it runs, its terminal. */
export interface DeploymentProcess {
  deployment_id: string;
  /** The Shell whose terminal runs it; empty before its first start. */
  shell_id: string;
  file: string;
  command: string;
  /** The loop's pid while it runs, else null. */
  pid: number | null;
  serving: boolean;
}

/** The text of the file a local deployment runs — mirror of `deployment.code`. */
export interface DeploymentCode {
  file: string;
  text: string;
}

/** The project page that lists and opens a project's deployments. */
export const PROJECT_DEPLOYMENTS_PAGE = 'project-deployments';
/** Option on that page: the deployment it opens. */
export const PROJECT_DEPLOYMENT_PARAM = 'deployment';
/** Option on that page: open the create dialog with this agent id preset as the main agent. */
export const PROJECT_DEPLOY_MAIN_AGENT_PARAM = 'deploy_main_agent';

/** The tag a deployment's process emits when its timeline moved (relayed to the app). */
export const DEPLOYMENT_TIMELINE_TAG = 'deployment.timeline';

/**
 * Deployment is THE placement record: this thing runs on that machine.
 *
 * Two axes, each declared once — `kind` says WHAT is placed (`runtime.agent`,
 * `runtime.web`, `compute.node`), `target.provider` says WHERE (`local`, `e2b`,
 * `gcp`). The row is parented to the deployed element and holds the same id on
 * the hub and here, so a cloud placement is adopted rather than re-minted.
 */

/** One value the hub holds for a cloud placement. Names only; `ts` is epoch seconds. */
export interface DeploymentSecretRow {
  name: string;
  written?: number;
  placed?: { ts: number; event: 'placed' | 'unplaced' | string; detail?: string };
}

/** A connection a cloud placement's machine may use (`Deployment.authorize`). */
export interface DeploymentAuthorizationRow {
  provider: string;
  permissions: string[];
  ts?: number;
}

export interface DeploymentSecretsInventory {
  secrets: DeploymentSecretRow[];
  authorizations: DeploymentAuthorizationRow[];
}

/** What pays for a deployment's turns and whether it can pay for one now (hub `deployment/<id>/funding`). */
export interface DeploymentFunding {
  /** `allocation` (its own sub-endpoint), `shared`, `default` (its owner's capped default) or `none`. */
  kind: 'allocation' | 'shared' | 'default' | 'none' | string;
  endpoint_typeid: string;
  name: string;
  /** The size the agent asks for (`sm`/`md`/`lg`), when it names one. */
  size?: string | null;
  /** The model that size — or the pinned model — resolves to. */
  model?: string | null;
  /** Why the next turn would be refused; empty = it can be paid for. */
  exhausted: string;
  /** It would be refused because a budget it was given is used up (not for a missing budget or model). */
  budget_used_up?: boolean;
}

@registerEntity
export class Deployment extends APIEntity<Deployment> implements IDeployment {
  static type: string = 'deployment';

  /** What pays for THIS deployment's turns, asked without spending. */
  async funding(): Promise<DeploymentFunding> {
    return this.get<DeploymentFunding>('funding');
  }

  /**
   * The cloud compute providers a deployment may be placed on — the hub's list (`deployment/providers`,
   * relayed by the desktop), in the hub's order. Throws when the hub cannot be asked (409: signed out).
   * Cached through `LazyAsset.DeployProviders`.
   */
  static async providers(): Promise<CloudDeployProvider[]> {
    const rows = await dataManager.callAction<undefined, string[]>(
      new ActionInfo('providers', Deployment.type, null, 'GET'),
    );
    return Array.isArray(rows) ? rows.filter(isNonEmptyString) : [];
  }

  name: string;
  identity: DeploymentIdentity;
  main_agent_id: string | null;
  main_agent_overrides: MainAgentOverrides;
  source_kind: DeploymentSourceKind;
  source_ref: string | null;
  exposes: EndpointDeclaration[];
  artifact_id: string | null;
  artifact_link_source: ArtifactLinkSource | null;
  target: DeploymentTarget;
  origin: PlacementOrigin | null;
  status: DeploymentStatus;
  provider_labels: Record<string, string>;
  observations: Partial<Record<DeploymentObservationKind, DeploymentObservation>>;
  source_revision: string | null;
  source_version: number | null;
  pending_upgrade: PendingUpgrade | null;
  project_id: string | null;
  environment: string;
  /** Its own token allocation on the hub (an `llm_endpoint` typeid); '' = its agent spends its owner's default. */
  llm_endpoint_typeid: string;
  agent_mode: AgentMode;
  channels: string[];
  idle_pause_seconds: number | null;
  template_deployment_id: string | null;
  person_key: string | null;
  tool_problems: Record<string, string>;

  constructor(entity: Partial<IDeployment> | IEntity = {}) {
    super(entity);
    const deployment = entity as Partial<IDeployment>;
    this.name = deployment.name ?? '';
    this.main_agent_id = deployment.main_agent_id ?? null;
    this.main_agent_overrides = deployment.main_agent_overrides ?? {};
    this.source_kind = deployment.source_kind ?? 'commit';
    this.source_ref = deployment.source_ref ?? null;
    this.identity = deployment.identity ?? (this.main_agent_id ? 'agent' : 'none');
    this.exposes = deployment.exposes ?? [];
    this.artifact_id = deployment.artifact_id ?? null;
    this.artifact_link_source = deployment.artifact_link_source ?? null;
    this.target = {
      provider: deployment.target?.provider ?? '',
      scope: deployment.target?.scope ?? '',
      location: deployment.target?.location ?? null,
    };
    this.origin = deployment.origin
      ? {
          kind: deployment.origin.kind ?? '',
          provider: deployment.origin.provider ?? '',
          external_id: deployment.origin.external_id ?? '',
          url: deployment.origin.url ?? '',
        }
      : null;
    this.status = {
      sync_state: deployment.status?.sync_state ?? 'current',
      provider_state: deployment.status?.provider_state ?? null,
      observed_at: deployment.status?.observed_at ?? null,
      message: deployment.status?.message ?? null,
    };
    this.provider_labels = normalizeProviderLabels(deployment.provider_labels);
    this.observations = normalizeObservations(deployment.observations);
    this.source_revision = deployment.source_revision ?? null;
    this.source_version = deployment.source_version ?? null;
    this.pending_upgrade = deployment.pending_upgrade ?? null;
    this.project_id = deployment.project_id ?? null;
    this.environment = deployment.environment || DEFAULT_CREDENTIAL_ENVIRONMENT;
    this.llm_endpoint_typeid = deployment.llm_endpoint_typeid ?? '';
    this.agent_mode = deployment.agent_mode ?? AgentMode.Shared;
    this.channels = deployment.channels ?? [];
    this.idle_pause_seconds = deployment.idle_pause_seconds ?? null;
    this.template_deployment_id = deployment.template_deployment_id ?? null;
    this.person_key = deployment.person_key ?? null;
    this.tool_problems = deployment.tool_problems ?? {};
    this.validateStructure();
  }

  override get dockPointer(): DockPointerData {
    return Deployment.dockPointerFor(this.id);
  }

  /** This deployment's own page, in its project's Deployments tab — or `null` when it is not a project's. */
  get projectPagePointer(): DockPointerData | null {
    const project = this.projectTypeId;
    return project ? Deployment.projectPagePointerFor(project.id, this.id) : null;
  }

  /**
   * The project's Deployments page (`/dock/project/<projectId>/project-deployments`), on deployment *id* when
   * given, or with *mainAgentId* preset as the main agent of a new one ("Deploy this agent").
   */
  static projectPagePointerFor(projectId: string, id?: string | null, mainAgentId?: string | null): DockPointerData {
    const options: Record<string, string> = {};
    if (id) options[PROJECT_DEPLOYMENT_PARAM] = id;
    if (mainAgentId) options[PROJECT_DEPLOY_MAIN_AGENT_PARAM] = mainAgentId;
    return new DockPointerData(ViewType.PROJECT, `${projectId}/${PROJECT_DEPLOYMENTS_PAGE}`, options);
  }

  /** Where deployment *id* opens, without loading it — an issue's "Open the deployment" names only the id. */
  static dockPointerFor(id: string): DockPointerData {
    return new DockPointerData(ViewType.WORLDVIEW, WorldViewProjection.DEPLOYMENT, {
      focus: `${Deployment.type}-${id}`,
      selected: `${Deployment.type}-${id}`,
    });
  }

  /** The project this places, or null (this computer's own row, a hub micro app). */
  get projectTypeId(): TypeId | null {
    const parent = this.parent_type_id;
    if (!parent || !isTypeId(parent)) return null;
    const typeId = new TypeId(parent);
    return typeId.type === 'project' ? typeId : null;
  }

  /** The agent that answers every call on this box, or null when it runs none. */
  get mainAgentTypeId(): TypeId | null {
    const main = this.main_agent_id;
    if (!main || !isTypeId(main)) return null;
    const typeId = new TypeId(main);
    return typeId.type === 'agent' ? typeId : null;
  }

  /** The id half of `mainAgentTypeId`. */
  get mainAgentId(): string | null {
    return this.mainAgentTypeId?.id ?? null;
  }

  /** Every deployment whose main agent is *agentId* (any project, any machine). */
  static async forMainAgent(agentId: string): Promise<Deployment[]> {
    return dataManager.query<Deployment>(Deployment.forMainAgentQuery(agentId));
  }

  /** The query behind {@link forMainAgent}, for a live list (`useEntitiesQuery`). */
  static forMainAgentQuery(agentId: string): QueryRequest {
    return new QueryRequest({
      type: Deployment.type,
      query: new QueryFilter({
        type: Deployment.type,
        match: new ExpressionNode({ main_agent_id: `agent-${agentId}` }),
        // Whose it is, for the role chip on its card.
        expand: ['permissions'],
      }),
      name: 'Deployment.forMainAgent',
    });
  }

  /** Whether this is this computer's own placement (`target.provider == 'local'`). */
  get isLocal(): boolean {
    return this.target.provider === 'local';
  }

  /** The id of the machine this runs on, or null when there is none or the stored id is not a typeid. */
  get computeNodeId(): string | null {
    const typeId = this.computeNodeTypeId;
    if (!typeId || !isTypeId(typeId)) return null;
    const parsed = new TypeId(typeId);
    return parsed.type === 'compute_node' ? parsed.id : null;
  }

  /** The machine this runs on, or null when the placement is not node-backed. */
  get computeNodeTypeId(): string | null {
    if (!NODE_PROVIDERS.has(this.target.provider)) return null;
    return this.origin?.external_id || null;
  }

  /**
   * Stop the machine, keep the row.
   *
   * Terminate is a pause: this row carries the placement's cost and activity
   * observations, and deleting it throws away the only record of what the box
   * cost. Deleting a Deployment destroys a real cloud resource, which is why
   * that path warns and this one does not.
   */
  async pause(): Promise<Deployment> {
    return new Deployment((await this.post('pause')) as IDeployment);
  }

  /** Start a paused machine again. */
  async resume(): Promise<Deployment> {
    return new Deployment((await this.post('resume')) as IDeployment);
  }

  /**
   * The address that enters the machine it answers the caller on: their own of a private deployment, made on their first
   * visit, or the one everybody shares (hub only).
   */
  async openMachine(): Promise<string> {
    return (await this.post<{ workspace_url: string }>('open')).workspace_url;
  }

  /**
   * Bring the machine to a source — the same one again when omitted. It runs once the agent has been quiet for ten
   * minutes or its machine sleeps (`pending_upgrade` until then); `now` waits only for the answer being given, and with
   * `sendId` it runs that waiting upgrade, whatever was published since. `publish` first publishes this computer's copy,
   * and `commitChanges` with it commits and pushes the project's changes before.
   * The answered row has no `pending_upgrade` when the machine already runs that version.
   */
  async update(
    source: { kind?: DeploymentSourceKind; ref?: string | null; publish?: boolean; commitChanges?: boolean; now?: boolean; sendId?: string } = {},
  ): Promise<Partial<IDeployment>> {
    const body = {
      ...(source.publish ? { publish: true } : {}),
      ...(source.commitChanges ? { commit_changes: true } : {}),
      ...(source.kind ? { source_kind: source.kind } : {}),
      ...(source.ref ? { source_ref: source.ref } : {}),
      ...(source.now ? { now: true } : {}),
      ...(source.sendId ? { send_id: source.sendId } : {}),
    };
    return ((await this.post('update', Object.keys(body).length ? body : undefined)) ?? {}) as Partial<IDeployment>;
  }

  /** How this computer's copy of the project stands against what the machine runs. */
  async localVersion(): Promise<LocalVersion | null> {
    return this.get<LocalVersion | null>('local_version');
  }

  /** Change (or clear, with null) the agent that answers on this box. */
  async setMainAgent(mainAgentId: string | null): Promise<Deployment> {
    return new Deployment((await this.post('set_main_agent', { main_agent_id: mainAgentId })) as IDeployment);
  }

  /** Set one launch override of the main agent here; `null` resets it to the agent's definition. */
  async setMainAgentOverride(field: MainAgentOverrideField, value: string | string[] | null): Promise<void> {
    await this.post('set_main_agent_override', { field, value });
  }

  /** What the hub holds for this cloud placement — each value's name, last write and last placement
   *  on its machine, and the connections its machine may use. Names only. */
  async secretsInventory(): Promise<DeploymentSecretsInventory> {
    const data = await this.get<Partial<DeploymentSecretsInventory> | null>('secrets');
    return { secrets: data?.secrets ?? [], authorizations: data?.authorizations ?? [] };
  }

  /** This deployment's own store on the hub (`deployment/<id>/env-var`): values that override the project's. */
  private overrideStore(): EntityEnv {
    return new EntityEnv(new TypeId(this.getType(), this.id), { hubReflect: true });
  }

  /** Override the project's value for `name` on this deployment only — write-only. `exists`: it already overrides. */
  async setOverride(name: string, value: string, exists: boolean): Promise<void> {
    const store = this.overrideStore();
    if (exists) await store.update(name, { value, var_type: EnvVarType.API_KEY });
    else await store.create({ name, value, var_type: EnvVarType.API_KEY });
  }

  /** Forget this deployment's own value for `name`: the project's value applies again. */
  async resetToProject(name: string): Promise<void> {
    await this.overrideStore().delete(name);
  }

  /** Let this placement's machine use your `provider` connection: it asks the hub for a fresh token
   *  when it needs one; your refresh token never leaves the hub. */
  async authorize(provider: string, permissions: string[] = []): Promise<void> {
    await this.post('authorize', { provider, permissions });
  }

  /** What your own machine `nodeId` lacks for this deployment that Flowpad can install there; with `install`,
   *  start installing it. Its end arrives as this row's `status.provider_state` (`installed` / `install_failed`). */
  async installOnMachine(nodeId: string, install: boolean): Promise<{ missing: string[]; installing: boolean }> {
    const data = (await this.post('install_on_machine', { node_id: nodeId, install })) as {
      missing?: string[];
      installing?: boolean;
    } | null;
    return { missing: data?.missing ?? [], installing: !!data?.installing };
  }

  /** Whether the hub makes the caller's read-only Google Cloud key: only for its own team (verified Langware
   * users). Anyone else sets a key of their own cloud. False when the hub cannot say. */
  static async hubMakesCloudKey(): Promise<boolean> {
    const info = new ActionInfo('current-user-cloud-key', null, null, 'GET');
    info.hubReflect = true;
    try {
      const data = await dataManager.callAction<void, { hub_makes?: boolean }>(info);
      return !!data?.hub_makes;
    } catch {
      return false;
    }
  }

  /** A fresh 30-day read-only Google Cloud key; the older one ends. */
  async renewMonitorKey(): Promise<void> {
    await this.post('renew_monitor_key', {});
  }

  /** Take `provider` back: the machine's next token ask is refused. */
  async revoke(provider: string): Promise<void> {
    await this.post('authorize', { provider, revoke: true });
  }

  /** As healthy as its least healthy service, by each endpoint's last check. Derived, never stored. */
  async health(): Promise<HealthState> {
    return worstHealth((await this.endpoints()).map((e) => e.health?.state ?? 'unknown'));
  }

  /** What this placement serves — for a cloud placement, as the hub has it now (held here at the hub's ids). */
  async endpoints(): Promise<ServiceEndpoint[]> {
    const data = await this.get<{ endpoints?: IServiceEndpoint[] } | null>('endpoints');
    return (data?.endpoints ?? []).map((row) => new ServiceEndpoint(row));
  }

  /**
   * What reached this deployment, what it ran and what it answered — newest first
   * (`GET deployment/<id>/timeline`); `conversation` narrows it to one thread, `before` pages back.
   */
  async timeline(
    opts: { limit?: number; before?: string | null; conversation?: string | null } = {},
  ): Promise<DeploymentTimeline> {
    const params = new URLSearchParams();
    if (opts.limit) params.set('limit', String(opts.limit));
    if (opts.before) params.set('before', opts.before);
    if (opts.conversation) params.set('conversation', opts.conversation);
    const qs = params.toString();
    const data = await this.get<DeploymentTimeline | null>(`timeline${qs ? `?${qs}` : ''}`);
    return data ?? { deployment_id: this.id, events: [], before: null };
  }

  /** A local deployment's process: its file, its terminal, its pid (`GET deployment/<id>/process`). */
  async process(): Promise<DeploymentProcess | null> {
    return this.get<DeploymentProcess | null>('process');
  }

  /** The Python file a local deployment runs (`GET deployment/<id>/code`). */
  async code(): Promise<DeploymentCode | null> {
    return this.get<DeploymentCode | null>('code');
  }

  /** Write the file; it runs from the next (re)start (`POST deployment/<id>/save_code`). */
  async saveCode(text: string): Promise<DeploymentCode> {
    return (await this.post('save_code', { text })) as DeploymentCode;
  }

  /** Stop the loop; the app runs the file again at once, in the same terminal (`POST deployment/<id>/restart`). */
  async restart(): Promise<DeploymentProcess> {
    return (await this.post('restart')) as DeploymentProcess;
  }

  /** The conversations it holds, the active ones first (`GET deployment/<id>/threads`). */
  async threads(): Promise<DeploymentThread[]> {
    const data = await this.get<{ threads?: DeploymentThread[] } | null>('threads');
    return data?.threads ?? [];
  }

  /**
   * Read on the hub, not held here (a private deployment's person placement, `fromHub`): this row's own actions --
   * threads, funding, health -- go to the hub too, which answers them off that person's machine.
   */
  hubHeld = false;

  /** The deployments the caller reaches on the hub, read through a desktop (`listOnHub`). */
  static listOnHub(): Promise<Deployment[]> {
    return listOnHub(Deployment.type, (data: IDeployment) => {
      const row = new Deployment(data);
      row.hubHeld = true;
      return row;
    });
  }

  /** A deployment this computer does not hold, read on the hub (`GET deployment/<id>`); null when it has none. */
  static async fromHub(deploymentId: string): Promise<Deployment | null> {
    const info = new ActionInfo('', Deployment.type, deploymentId, 'GET');
    info.hubReflect = true;
    const data = await dataManager.callAction<unknown, IDeployment | null>(info);
    if (!data || !(data as { id?: string }).id) return null;
    const row = new Deployment(data);
    row.hubHeld = true;
    return row;
  }

  protected override get<R>(action: string, query?: Record<string, unknown>): Promise<R> {
    if (!this.hubHeld) return super.get<R>(action, query);
    const info = new ActionInfo(action, this.getType(), this.id, 'GET');
    if (query && Object.keys(query).length) info.queryParameters = query;
    info.hubReflect = true;
    return dataManager.callAction<undefined, R>(info);
  }

  protected override post<R>(action: string, body?: Record<string, unknown>): Promise<R> {
    if (!this.hubHeld) return super.post<R>(action, body);
    const info = new ActionInfo(action, this.getType(), this.id, 'POST');
    if (body) info.bodyParameters = body;
    info.hubReflect = true;
    return dataManager.callAction<undefined, R>(info);
  }

  /**
   * The threads of a deployment this computer does not hold (a private deployment's person placement): read on
   * the hub, which forwards to that person's machine (`GET deployment/<id>/threads`).
   */
  static async hubThreads(deploymentId: string): Promise<DeploymentThread[]> {
    const info = new ActionInfo('threads', Deployment.type, deploymentId, 'GET');
    info.hubReflect = true;
    const data = await dataManager.callAction<unknown, { threads?: DeploymentThread[] } | null>(info);
    return data?.threads ?? [];
  }

  /** The latest runs on a cloud machine, read through the hub. This computer's runs are the local run list. */
  async runs<T = Record<string, unknown>>(limit: number): Promise<T[]> {
    const data = await this.get<{ runs?: T[] } | null>(`runs?limit=${encodeURIComponent(String(limit))}`);
    return data?.runs ?? [];
  }

  private validateStructure(): void {
    const errors: string[] = [];
    if (!isNonEmptyString(this.name)) errors.push('name is required');
    if (!isNonEmptyString(this.target.provider)) errors.push('target.provider is required');
    if (!isNonEmptyString(this.target.scope)) errors.push('target.scope is required');
    if (!['current', 'stale', 'partial', 'error'].includes(this.status.sync_state)) {
      errors.push(`invalid status.sync_state: ${this.status.sync_state}`);
    }
    if (this.artifact_link_source && !['manual', 'gcp_label'].includes(this.artifact_link_source)) {
      errors.push(`invalid artifact_link_source: ${this.artifact_link_source}`);
    }
    if (errors.length > 0) {
      throw new Error(`Invalid Deployment structure: ${errors.join(', ')}`);
    }
  }
}

function normalizeObservations(
  observations: Partial<Record<DeploymentObservationKind, DeploymentObservation>> | undefined,
): Partial<Record<DeploymentObservationKind, DeploymentObservation>> {
  if (observations === undefined) return {};
  if (!observations || Array.isArray(observations) || typeof observations !== 'object') {
    throw new Error('Invalid Deployment structure: observations must be an object');
  }
  const normalized: Partial<Record<DeploymentObservationKind, DeploymentObservation>> = {};
  const supportedKinds = new Set<DeploymentObservationKind>(['cost', 'size', 'activity']);
  for (const key of Object.keys(observations)) {
    if (!supportedKinds.has(key as DeploymentObservationKind)) {
      throw new Error(`Invalid Deployment structure: invalid observation kind: ${key}`);
    }
  }
  for (const kind of ['cost', 'size', 'activity'] as const) {
    const observation = observations[kind];
    if (!observation || typeof observation !== 'object') continue;
    const coverage = observation.coverage ?? 'available';
    const value = observation.value ?? null;
    const hasValue = typeof value === 'number' && Number.isFinite(value);
    if (!['available', 'unavailable', 'unattributed', 'stale'].includes(coverage)) {
      throw new Error(`Invalid Deployment structure: invalid observations.${kind}.coverage: ${coverage}`);
    }
    if ((coverage === 'available' || coverage === 'stale') && (!hasValue || !isNonEmptyString(observation.unit))) {
      throw new Error(`Invalid Deployment structure: observations.${kind} requires a finite value and unit`);
    }
    if ((coverage === 'unavailable' || coverage === 'unattributed') && observation.value != null) {
      throw new Error(`Invalid Deployment structure: observations.${kind} must not carry a value`);
    }
    if (!isNonEmptyString(observation.observed_at) || !isNonEmptyString(observation.source)) {
      throw new Error(`Invalid Deployment structure: observations.${kind} requires observed_at and source`);
    }
    if (!isNonEmptyString(observation.metric)) {
      throw new Error(`Invalid Deployment structure: observations.${kind} requires metric`);
    }
    const observedAt = normalizeTimestamp(observation.observed_at, `observations.${kind}.observed_at`);
    const source = observation.source.trim();
    const unit = normalizeOptionalText(observation.unit, `observations.${kind}.unit`);
    const windowStart = normalizeOptionalTimestamp(observation.window_start, `observations.${kind}.window_start`);
    const windowEnd = normalizeOptionalTimestamp(observation.window_end, `observations.${kind}.window_end`);
    if ((windowStart === null) !== (windowEnd === null)) {
      throw new Error(`Invalid Deployment structure: observations.${kind} window requires both endpoints`);
    }
    if (windowStart && windowEnd && Date.parse(windowStart) >= Date.parse(windowEnd)) {
      throw new Error(`Invalid Deployment structure: observations.${kind} window_start must be before window_end`);
    }
    if ((kind === 'cost' || kind === 'activity') && (!windowStart || !windowEnd)) {
      throw new Error(`Invalid Deployment structure: ${kind} observation requires a declared window`);
    }
    normalized[kind] = {
      metric: normalizeKind(observation.metric),
      coverage,
      value,
      unit,
      observed_at: observedAt,
      window_start: windowStart,
      window_end: windowEnd,
      source,
    };
  }
  return normalized;
}

const RFC3339_PATTERN = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.\d+)?(Z|[+-](\d{2}):(\d{2}))$/;

function normalizeTimestamp(value: unknown, field: string): string {
  if (typeof value !== 'string') throw new Error(`Invalid Deployment structure: ${field} must be a string`);
  const timestamp = value.trim();
  const match = RFC3339_PATTERN.exec(timestamp);
  if (!match || !isValidRfc3339Parts(match) || Number.isNaN(Date.parse(timestamp))) {
    throw new Error(`Invalid Deployment structure: ${field} must be RFC3339 with a timezone`);
  }
  return timestamp;
}

function isValidRfc3339Parts(match: RegExpExecArray): boolean {
  const year = Number(match[1]);
  const month = Number(match[2]);
  const day = Number(match[3]);
  const hour = Number(match[4]);
  const minute = Number(match[5]);
  const second = Number(match[6]);
  const offsetHour = match[8] === undefined ? 0 : Number(match[8]);
  const offsetMinute = match[9] === undefined ? 0 : Number(match[9]);
  if (year < 1 || month < 1 || month > 12 || hour > 23 || minute > 59 || second > 59) return false;
  if (offsetHour > 23 || offsetMinute > 59) return false;
  const leapYear = year % 4 === 0 && (year % 100 !== 0 || year % 400 === 0);
  const days = [31, leapYear ? 29 : 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
  return day >= 1 && day <= days[month - 1];
}

function normalizeOptionalTimestamp(value: unknown, field: string): string | null {
  if (value === undefined || value === null) return null;
  return normalizeTimestamp(value, field);
}

function normalizeOptionalText(value: unknown, field: string): string | null {
  if (value === undefined || value === null) return null;
  if (typeof value !== 'string') throw new Error(`Invalid Deployment structure: ${field} must be a string`);
  return value.trim() || null;
}

function normalizeProviderLabels(labels: Record<string, string> | undefined): Record<string, string> {
  if (!labels || Array.isArray(labels) || typeof labels !== 'object') return {};
  return Object.fromEntries(
    Object.entries(labels).filter((entry): entry is [string, string] => typeof entry[1] === 'string'),
  );
}
