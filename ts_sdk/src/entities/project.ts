import type { AgentMode } from './deployment';
import type { AssetScanResult } from '../process/asset-descriptor';
import {
  APIEntity,
  dataManager,
  isNonEmptyString,
  registerEntity,
  shareRecipients,
  type ShareInvitee,
} from '../APIEntity';
import type { IEntity } from '../IEntity';
import { getRaw } from '../client';
import { ExpressionNode, QueryFilter, QueryRequest } from '../FlowSync/query';
import {
  ActionInfo,
  TypeId,
  gitOriginFromUrl,
  type GitOrigin,
  EMPTY_PUBLISHED_DIRECTORY,
  EMPTY_PUBLISHED_VIEW,
  type InstallPublishedResult,
  type PublishedAsset,
  type PublishedDirectory,
  type InstallRequest,
  type PublishedView,
  type RequestInstallResult,
  BROWSERS_CHANGED_TAG,
  type IBrowser,
  accountKey,
  type IStakeholders,
  type StakeholderKind,
} from '../models';
import { DockPointerData } from '../models/DockPointer';
import { type GitShare, gitShareFrom } from '../models/GitShare';
import type { AssetSource } from '../process/asset-descriptor';
import { targetOf } from '../tags/EventBus';
import { onNews } from '../tags/on-news';
import { isHubOnly } from '../utils/hub-runtime';
import { EntityEnv, EnvVarType } from '../models/env_var';
import { ViewType } from '../utils/ui/view-types';
import type { CredentialRequirement, CredentialVarKind } from './credential';
import { SubAgent } from './subagent';
import { Artifact, IArtifact } from './artifact';
import type { DeploymentIdentity, DeploymentSourceKind, IDeployment } from './deployment';
import type {
  AgentPlannedDeployment,
  AgentReadiness,
  AgentRequirement,
  AgentTokenAllocation,
  CloudDeployProvider,
} from './agent';
import type { ActivityProgressSpec } from '../activity';
import { type ConversationParticipant } from './conversation';
import { ComputeNode } from './compute_node';
import { GitWorkdir } from './git-workdir';
import { Workspace } from './workspace';
import { Wiki } from './wiki';
import type { ShareResult } from './members';
import type {
  DependencyState,
  ProjectLoadResult,
  IProject,
  ProjectContextDirInfo,
  ProjectCustomization,
  ProjectMember,
  SetupTreeResult,
} from './project-types';
export type * from './project-types';

/** Whose version of the lines two people changed stays when a project is published. */
export enum KeepVersion {
  Mine = 'mine',
  Theirs = 'theirs',
}

/** A shared deployment's public link and invite codes when it moves to a person's own machine: they go on, and open
 *  that machine, or they end. */
export enum MoveSharing {
  Keep = 'keep',
  Close = 'close',
}

/** Who a Project share invites beyond the bare people list. */
export interface ProjectInviteOptions {
  /** Teams (``team-<uuid>``) the backend grants on the hub as one group principal each. */
  teams?: TypeId[];
  /** The sharer's personal note, carried in every invite and its message. */
  note?: string;
}

/**
 * The error a project share throws when NOTHING landed — no person invited and
 * no team granted — while at least one recipient failed: the backend's own
 * sentence for the first failure. Null otherwise, including a partial failure,
 * which the caller reads per recipient from the result.
 * `Project.share` throws it; a caller of `Project.invite` can throw the same one.
 */
export function inviteFailure(result: ShareResult): Error | null {
  const { invited, failed, granted_teams: granted = [], failed_teams: failedTeams = [] } = result;
  // Only a share where NOTHING landed is an error. A partial failure is
  // reported per recipient in the result (the members popover renders it).
  if (invited.length || granted.length) return null;
  if (!failed.length && !failedTeams.length) return null;
  const who = [...failed.map((r) => r.email ?? r.user_id ?? '?'), ...failedTeams.map((t) => t.name ?? t.team)].join(
    ', ',
  );
  const message = failed[0]?.message ?? failedTeams[0]?.message;
  return new Error(`Could not invite ${who}: ${message}`);
}

export interface ResolveProjectResult {
  project_id: string;
  session_code: string;
  name: string | null;
  host_name: string | null;
  members_count: number;
}

/** The context fields a dependency action answers with — the resolved
 *  dependencies' folders, as the entity carries them. */
export interface ProjectContextPayload {
  include_dirs: string[];
  context_roots: string[];
  context_dir_infos: ProjectContextDirInfo[];
}

/** `GET project/<id>/dependencies`. */
export interface ProjectDependencies {
  dependencies: DependencyState[];
  /** Required dependencies that are not here and whose warning was not dismissed. */
  warnings: DependencyState[];
  /** True while the background resolve that opening the project started is still
   *  running — `missing` may only mean "not fetched yet". */
  resolving: boolean;
  /** Only with `{ declarers: true }`: every asset whose own flow.json declares
   *  dependencies, with ALL its entries — `dependencies` above lists each once. */
  declarers?: DependencyDeclarer[];
}

/** One entry of an asset's own flow.json, as written. */
export interface DeclaredDependency {
  key: string;
  source: string;
  /** The id an id entry names; null for a location. */
  typeid: string | null;
  name: string;
  /** How the dependency it names stands here, if the walk reached it. */
  state: DependencyState['state'] | null;
}

/** An asset whose own flow.json declares dependencies; `name` is its own folder name. */
export interface DependencyDeclarer {
  asset: string | null;
  name: string;
  type: string | null;
  /** Its folder, relative to the project root when inside it. */
  path: string | null;
  /** The entry label that reached it, for one reached through another asset. */
  label: string | null;
  /** How the walk reached it: `[]` for one of the project's own assets. */
  via_path: string[];
  dependencies: DeclaredDependency[];
}

/** What `adoptHelpdeskFromGit` found after attaching the repo.
 *
 * A closed set rather than a handful of booleans, because each value is a
 * different sentence to a person — and two of them are outright warnings:
 *
 * - `adopted` / `already_adopted` — a desk arrived and it IS the one that will
 *   serve this project.
 * - `shadowed` — a desk arrived but ANOTHER desk resolves first and keeps every
 *   ticket. Never render this as success: the customer would believe their
 *   requests now reach the new vendor when they do not.
 * - `no_manifest` — the repo carries no desk. The folder stays attached (it is
 *   still a fine dependency); offer `removeDependency` rather than
 *   removing it for them.
 * - `invalid_desk_project_id` — a desk is here but names no usable queue, so
 *   tickets would fall through to the hub's default desk, i.e. someone else.
 * - `no_portal_project` — a desk is here but its checkout has no Project row,
 *   so the portal cannot be opened.
 */
export type AdoptHelpdeskOutcome =
  | 'adopted'
  | 'already_adopted'
  | 'shadowed'
  | 'no_manifest'
  | 'invalid_desk_project_id'
  | 'no_portal_project';

export interface AdoptHelpdeskResult {
  outcome: AdoptHelpdeskOutcome;
  /** The `flow.json` dependency the repo was added as. */
  dependency: string;
  /** Local checkout of the repo that was attached. Always present. */
  path: string;
  already_linked: boolean;
  /** Null for `no_manifest`; set for every other outcome. */
  helpdesk_id: string | null;
  /** Repo-controlled — never proof of who the desk is. */
  display_name: string | null;
  welcome_message: string | null;
  avatar_url: string | null;
  /** Hub project that owns the ticket queue. Null when the manifest named none. */
  desk_project_id: string | null;
  /** The local Project bound to the portal checkout — what you navigate to.
   *  Null for `no_manifest` / `invalid_desk_project_id` / `no_portal_project`. */
  portal_project_id: string | null;
  /** Only on `shadowed`: the desk that actually serves, and keeps serving. */
  shadowed_by: {
    path: string;
    display_name: string | null;
    desk_project_id: string;
  } | null;
}

/** One value a setup requirement needs (`SetupVarSpec`). Names only, never a value. */
export interface ProjectSetupVar {
  env_var: string;
  label: string;
  hint: string;
  help_url: string;
  pattern: string;
  secret: boolean;
  /** A file's content (a key file) — asked with a file picker. */
  file: boolean;
  present: boolean;
  /** `ONE_OF`: one of the requirement's `ONE_OF` variables is enough. */
  required?: CredentialRequirement;
  kind?: CredentialVarKind;
  /** `cli`: the command that signs in on this machine; empty otherwise. */
  login?: string;
}

/** A requirement skipped in a project's setup on THIS machine (`SetupSkipSpec`, on its record). */
export interface ProjectSetupSkip {
  at: number;
  by: string;
  note: string;
}

/** How a skip is made: `local` marks the record here; `always` removes the asset from the project (staged in git). */
export type ProjectSetupSkipScope = 'local' | 'always';

/** One thing to set up (`SetupRequirementSpec`): a credential (env or oauth), a dependency, a source, a web app,
 *  or a gap. */
export interface ProjectSetupRequirement {
  /** `dependency`: a dependency that is not here — name = the dependency, title = its source, note = why.
   *  `oauth` is retired: a connection is a `pack` whose `credential_kind` is `oauth`. */
  kind: 'pack' | 'gap' | 'dependency' | 'tool' | 'source' | 'webapp' | 'automation';
  name: string;
  title: string;
  /** pack: what the credential is needed for, in one line, and the full reason (`CredentialSpec`). */
  needed_for?: string;
  justification?: string;
  /** The record it IS (a credential, data source, web app; the project for a dependency or a tool). */
  typeid: string;
  /** pack: `env` (values to provide) or `oauth` (a provider's grant to connect). */
  credential_kind?: 'env' | 'oauth';
  provider?: string;
  /** oauth: the provider's scope group (empty: its default group). */
  group?: string;
  scopes?: string[];
  vars: ProjectSetupVar[];
  used_by: string[];
  note: string;
  satisfied?: boolean | null;
  /** The project does not work without it; `false` turns a feature on and never counts. */
  required: boolean;
  skipped: ProjectSetupSkip | null;
  /** The installed assets it exists for — what "Skip → Always" uninstalls (`RootRef`). */
  roots?: ProjectSetupRoot[];
  /** Whether "Skip → Always" can remove it from the project, and if not, why. */
  can_skip_always: boolean;
  why_not_always: string;
  /** Its node in the project's setup tree — the `root` that runs this step alone. */
  node?: string;
  /** pack: the credential declares a test, and its last result on this machine. */
  has_test?: boolean;
  test_result?: { state: 'ok' | 'invalid' | 'error'; detail: string; at: string } | null;
}

/** An installed asset of the project a requirement exists for. Drivers and shipped templates never are one. */
export interface ProjectSetupRoot {
  typeid: string;
  kind: 'data_source' | 'agent' | 'webapp' | 'dependency' | 'credential' | string;
  name: string;
  asset_ref: string;
}

/** One part of a project's status on this machine — mirror of `StatusPartSpec`
 *  (`flow_sdk/schema/data_spec/project_status_spec.py`). */
export interface ProjectStatusPart<T = unknown> {
  /** The part's last answer; null when it was never answered here. */
  value: T | null;
  /** Epoch seconds of that answer. */
  checked_at: number | null;
  ttl_s: number;
  /** Something it reads changed: the next read refreshes it. */
  stale: boolean;
  /** A refresh is running now. */
  checking: boolean;
  /** Why the last refresh failed; empty when it did not. */
  error: string;
}

/** A project's status on this machine, by part — mirror of `ProjectStatusSpec`. `setup` holds a
 *  `ProjectReadiness`. */
export interface ProjectStatus {
  project_id: string;
  parts: { setup?: ProjectStatusPart<ProjectReadiness> } & Record<string, ProjectStatusPart | undefined>;
}

/** What "Use mine" copied into the project's hub store (`secrets_use_mine`). Names only. */
export interface ProjectSecretsUseMine {
  copied: string[];
  not_here: string[];
  hub_funded: string[];
}

/** `GET project/<id>/setup-requirements` — is this project ready here? */
export interface ProjectReadiness {
  project_id: string;
  ready: boolean;
  /** What still needs someone — required, not skipped. What the setup wizard walks through. */
  to_do: ProjectSetupRequirement[];
  /** What turns a feature on and is not set up yet: listed, never counted. */
  optional?: ProjectSetupRequirement[];
  /** What was skipped on this machine: listed with an Undo. */
  skipped?: ProjectSetupRequirement[];
  /** What no credential declares: shown, never runnable. */
  gaps: ProjectSetupRequirement[];
  /** Dependencies (cloned by Flowpad, or Local) that are behind their remote. Never part of `ready`. */
  updates?: number;
  /** What is set up already (not skipped): the Project setup page lists it as Ready. */
  set_up?: ProjectSetupRequirement[];
}

/** One process of a project's app (`GET project/<id>/app-ports`). */
export interface ProjectAppPort {
  app: string;
  /** `page`, or a service's name. */
  process: string;
  declared: number | null;
  required: boolean;
  /** `running`, `stopped`, or `conflict` (its port is held by another program). */
  state: string;
  port: number | null;
  pid: number | null;
  note: string;
  /** The log the process writes, when Flowpad started it and it is running. */
  log?: string | null;
  /** What the running process no longer matches in the saved definition (`port 3300 → 3301`,
   *  `start command`): a restart applies them. */
  changes?: string[];
}

/** `GET project/<id>/setup-run` — the app-run setup: going or not, and its tree so far. */
export interface ProjectSetupRun {
  /** The run's address — what its questions name (`Question.run`). */
  run: string;
  running: boolean;
  tree: SetupTreeResult | null;
}

/** One of `POST new-cloud-projects` — a `ProjectOpenLinkSpec` set-up link. */
export interface NewCloudProjectLink {
  project_id: string;
  /** A project origin as JSON — what the set-up dialog clones. */
  git_origin: string;
  title?: string;
  /** Who shared it — whoever invited this user to the project. */
  sender_name?: string;
  /** Its name is already this project's here: the set-up asks — open that one, or
   *  install this one under another name ({@link Project.installFromHub}). */
  existing_project_id?: string;
  /** A free name to offer instead, when {@link existing_project_id} is set. */
  suggested_name?: string;
}

/** What a project is for — mirror of `flow_sdk/schema/data_spec/project_manifest_spec.py` `ProjectSubkind`. */
export type ProjectSubkind = 'standard' | 'controller' | 'addon';

/** `GET project/<id>/home-page` — `Project.open_home_page()`. */
export interface ProjectHomePage {
  lifecycle?: ProjectLoadResult | null;
  /** The declared asset's TypeId, once it resolves inside this project. */
  asset: string | null;
  type: string | null;
  /** Set when the backend tried and failed; the rest is null alongside it. */
  error?: string;
  /** A web app home that was not up: the address of the run bringing it up (the app's own setup node, load
   *  phase). The app view adopts that run by root and shows "Setting things up" until the server answers.
   *  Null when the app was up already, or is files Flowpad serves itself. */
  load_run?: string | null;
}

// ---------------------------------------------------------------------------
// Asset menu — 1:1 mirror of `flow_sdk/builtin/asset_menu.py`. Snake_case is the
// wire's and is kept verbatim: new fields land on the backend model first, this
// file only reflects them.
//
// The menu is STRUCTURE + COUNTS, never leaves. Type rows still load their
// entities lazily from `/search` on expand, and the filesystem subtree under a
// folder row stays lazy DFS browsing — nothing that is lazy today becomes eager
// because of this payload.
// ---------------------------------------------------------------------------

/** One per-type row of a node's menu. Counts only — icon, label, and view-mode
 *  tier are looked up from the bootstrap type registry the client already
 *  holds, never re-sent per response. */
export interface ProjectMenuGroup {
  type_name: string;
  /** Assets under THIS node's own directory. */
  own_count: number;
  /** Accumulated: own plus every descendant's, so a collapsed row tells the
   *  truth about what is under it. */
  count: number;
}

/** One directory in the menu: the project's own mount, or a dependency's folder.
 *  Recursive by construction — a dependency that is itself a Project
 *  carries that Project's own dependencies, 3+ levels deep. */
export interface ProjectMenuNode {
  /** Canonical POSIX path — the node's identity. */
  path: string;
  name: string;
  /** 'project_dir' for the root, 'context_dir' for every descendant. */
  source: AssetSource;
  /** Distance from the root project (root = 0). */
  depth: number;
  /** Null when this folder is not a Project (then `children` is always empty —
   *  only a Project has dependencies of its own). */
  project_id: string | null;
  is_project: boolean;
  /** The linked Folder entity, from `context_dir_infos`. */
  folder_typeid: string | null;
  /** "git" | "local" — git-backed folders render distinctly. */
  origin_kind: string | null;
  /** Null for non-project nodes. True when the project has no index sentinel,
   *  so its zero counts mean "never scanned", not "empty". */
  never_indexed: boolean | null;
  groups: ProjectMenuGroup[];
  children: ProjectMenuNode[];
}

export interface ProjectAssetMenu {
  root: ProjectMenuNode;
  truncated: boolean;
}

export interface ProjectAssetMenuOptions {
  /** Narrow to these record types. Default: every browseable scannable type. */
  types?: string[];
  /** Recurse into dependencies that are themselves Projects. Default true. */
  recursive?: boolean;
  /** Hard cap on DFS depth (root = 0). Backend clamps to 1..16. */
  maxDepth?: number;
}

interface ProjectAssetMenuResponse {
  menu?: ProjectAssetMenu;
}

/** Said when a project's (the target) packages are done being fetched: an answer given meanwhile is not the last word. */
export const DEPENDENCIES_CHANGED_TAG = 'dependencies.changed';

/** Listeners for "this project's dependencies changed", keyed by project id, and how to stop hearing its news. */
const dependencyListeners = new Map<string, { calls: Set<() => void>; offNews: () => void }>();

/**
 * Call `listener` whenever a dependency verb on `projectId` settles — from ANY
 * Project instance or surface — so every view showing its dependencies reads
 * them again. Fires after failures too: a refused add may still have written
 * `flow.json`, and the states are the backend's to report. Fires as well when a
 * background resolve ended after answering this page in the middle of it.
 * Returns the unsubscribe.
 */
export function onProjectDependenciesChanged(projectId: string, listener: () => void): () => void {
  let held = dependencyListeners.get(projectId);
  if (!held) {
    const target = targetOf('project', projectId);
    held = { calls: new Set(), offNews: onNews(DEPENDENCIES_CHANGED_TAG, () => onResolveEnded(projectId), target) };
    dependencyListeners.set(projectId, held);
  }
  held.calls.add(listener);
  return () => {
    if (!held.calls.delete(listener) || held.calls.size) return;
    dependencyListeners.delete(projectId);
    held.offNews();
  };
}

const dependencyReads = new Map<string, Promise<ProjectDependencies>>();
/** The projects answered while the backend was still resolving. */
const answeredMidResolve = new Set<string>();

/** Every window hears of every project opened: only one still owed an answer has anything to read again. */
function onResolveEnded(projectId: string): void {
  const reading = [...dependencyReads.keys()].some((key) => key.startsWith(`${projectId} `));
  if (answeredMidResolve.delete(projectId) || reading) notifyDependenciesChanged(projectId);
}

function notifyDependenciesChanged(projectId: string): void {
  // A read started before this change answers for the old state: the refetches below start new ones.
  for (const key of [...dependencyReads.keys()]) if (key.startsWith(`${projectId} `)) dependencyReads.delete(key);
  for (const listener of [...(dependencyListeners.get(projectId)?.calls ?? [])]) listener();
}

/** Dependency load outcomes are announced to presentation surfaces; SDK never approves setup. */
const dependencyLoadListeners = new Set<(dependency: DependencyState, consumerProjectId: string) => void>();
export function onDependencyLoaded(
  listener: (dependency: DependencyState, consumerProjectId: string) => void,
): () => void {
  dependencyLoadListeners.add(listener);
  return () => {
    dependencyLoadListeners.delete(listener);
  };
}

const projectLoadListeners = new Set<(projectId: string) => void>();
const lastProjectLoad = new Map<string, string>();
export function onProjectLoadChanged(listener: (projectId: string) => void): () => void {
  projectLoadListeners.add(listener);
  return () => {
    projectLoadListeners.delete(listener);
  };
}
function notifyProjectLoad(result: ProjectLoadResult | null): void {
  if (!result) return;
  const fingerprint = JSON.stringify(result);
  if (lastProjectLoad.get(result.project_id) === fingerprint) return;
  lastProjectLoad.set(result.project_id, fingerprint);
  for (const listener of projectLoadListeners) listener(result.project_id);
}

const LOCAL_MEMBER_ID_KEY = 'flowpad.collaboration.member_id';

function uuid(): string {
  if (typeof crypto !== 'undefined' && typeof crypto.randomUUID === 'function') {
    return crypto.randomUUID();
  }
  return 'xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx'.replace(/[xy]/g, (c) => {
    const r = (Math.random() * 16) | 0;
    const v = c === 'x' ? r : (r & 0x3) | 0x8;
    return v.toString(16);
  });
}

export function getOrCreateLocalMemberId(): string {
  try {
    const existing = localStorage.getItem(LOCAL_MEMBER_ID_KEY);
    if (existing) return existing;
    const fresh = uuid();
    localStorage.setItem(LOCAL_MEMBER_ID_KEY, fresh);
    return fresh;
  } catch {
    return uuid();
  }
}

/** What a browser choice holds: a browser's id (`<app>:<profile>`); "" for none. */
export type SessionBrowser = string;
/** A session's choice that is no browser at all: the person removed it from the session. */
export const NO_BROWSER: SessionBrowser = 'none';

/** The browser a session has (`BrowserLaunch`), or why it has none. */
export interface SessionBrowserLaunch {
  /** The browser's id; "" when the session has none. */
  browser: SessionBrowser;
  name: string;
  /** The driver that reaches it; "" with no browser. */
  kind: string;
  /** Who decided: the person's order for the session, its launch, a tab it was given, or this computer's
   *  selected browser. */
  source: 'user' | 'launch' | 'tab' | 'selected' | 'none';
  /** The session's worker, by vendor key. */
  worker: string;
  /** With no browser, the one that was asked for; "" when none was. */
  asked: SessionBrowser;
  /** With no browser, why. */
  reason:
    | ''
    | 'nothing_selected'
    | 'not_on_this_computer'
    | 'setup_required'
    | 'worker_cannot_use'
    | 'control_off'
    | 'removed';
}

export interface BrowserStatus {
  /** The browser selected on this computer, for every project; "" when none is. */
  selected: SessionBrowser;
  /** Browser control on this computer. Off: the selected browser is given to no session, and a session is
   *  told nothing about browsers unless it was given one by name. Absent (an older backend) = on. */
  control?: boolean;
  /** For a session: the browser it launches with; else what a new session here would get. */
  session: SessionBrowserLaunch;
  /** One per browser profile on this machine: the menu's rows, and what `flow browser list` prints. */
  browsers: IBrowser[];
  /** The ids of those the session can be moved to: set up, and within its worker's reach. */
  choices: SessionBrowser[];
  /** The pages open in each of Flowpad's own browsers, by browser id; a person's own profile is not listed. */
  tabs?: Record<string, { host: string; title: string }[]>;
  last_use: { family: string; tool: string; url: string; at: string | null; failed: boolean } | null;
}

@registerEntity
export class Project extends APIEntity<Project> {
  static type: string = 'project';
  computeNode?: ComputeNode | null = null;
  // ── Hub collaboration (Project as a shared unit — mirrors Conversation) ──
  /** Hub role roster [{user_id, email, name, role}] — the generic ``members``
   *  cache from the Entity base (redeclared with a default so readers get an
   *  array). This is what the Members UI (`useMembers`) reads; distinct from the
   *  local presence `presence` overlay below. The project's own (uuid4) id is the
   *  shared hub identity — no separate cloud id. */
  members: ConversationParticipant[] = [];
  /** Portable repository identity received with a shared project (the hub sends it as `git_origin`). */
  origin: GitOrigin | null = null;
  /** When this desktop instance successfully published the Project to Hub. */
  hub_published_at: string | null = null;
  /** Files of which another member published a change to the same lines changed here; they wait for `keepVersion`. */
  version_conflicts: string[] = [];
  /** Last UI view mode used in this project (vibe|standard|advanced|dev);
   *  applied on project load so the mode is remembered per project. */
  last_mode: string | null = null;
  /** UI language for this project, as a supported locale code (en-US|he|ar);
   *  applied on project load so entering the project switches the app language. */
  locale: string | null = null;
  /** The colour of its own `icon`, a note colour; null = the colour of the text around it. Written by `setOwnIcon`. */
  icon_color: string | null = null;
  // ── Collaboration overlay (merged from the former CollaborationSpace) ──
  session_code: string | null = null;
  host_member_id: string | null = null;
  /** Local collaboration presence (session-code join, no roles). Renamed from
   *  `members` so that name is free for the hub role roster. */
  presence: ProjectMember[] = [];
  /** The rooms and people attached to this project without being its members. Kept on this machine only. */
  stakeholders: IStakeholders = { rooms: [], profiles: [] };
  /** The resolved dependencies' folders: extra directories auto-added to every
   *  agentic worker's --add-dir set and browseable in the Explorer as their own
   *  root. Mirrors the backend Project.include_dirs. */
  include_dirs: string[] = [];
  /** The project's own root followed by its context roots, canonicalized —
   *  mirror of the backend computed `Project.context_roots`. The one answer to
   *  "which directories count as this project's"; do NOT re-derive it from
   *  `fs_storage_mount_path` + `include_dirs`, which canonicalizes differently. */
  context_roots: string[] = [];
  /** Per-resolved-dependency info (path, origin_kind, dependency name). Mirrors
   *  the backend computed Project.context_dir_infos — same paths/order as
   *  include_dirs. A dependency with no local folder (missing, not installed)
   *  is absent here; `dependencies()` lists every declared one. */
  context_dir_infos: ProjectContextDirInfo[] = [];
  /** Optional per-project home branding from `.flow/customization/`. Mirrors the
   *  backend computed `Project.customization`. Read-only. */
  customization: ProjectCustomization = {};
  /** This project's status on this machine — mirror of the backend computed `Project.local_status`, carried
   *  on every push of the row. Read it through `useProjectStatus`, which also asks for stale parts. */
  local_status: ProjectStatus | null = null;
  /** True when this project is app-managed — SDK-shipped (the Flowpad
   *  Assistant), the agent mount root, or a help-desk portal checkout. Mirror
   *  of the backend computed `Project.hidden`; read-only, and the ONE answer to
   *  "is this a project the user works in". Do NOT re-derive it from `system`
   *  or from the uname: the portal is recognised by where it LIVES, and
   *  `system` means the narrower "SDK-shipped". See `isHiddenProject`. */
  hidden: boolean = false;
  /** Mirror of the backend stored `Project.scratch`: a tool's own working folder, left out of the project list. */
  scratch: boolean = false;
  /** The folder's own name when it is not the project's name (a rename changes the
   *  name, never the folder), else null. Mirror of the backend computed
   *  `Project.folder_name_mismatch`, compared the way project names are; read-only. */
  folderNameMismatch: string | null = null;

  constructor(entity: Partial<IProject> = {}) {
    super(entity);
    this.members = (entity.members as ConversationParticipant[] | undefined) ?? [];
    // The hub sends the git kind under its wire name `git_origin`; a local row says `origin`.
    const hubOrigin = (entity as { git_origin?: GitOrigin | null }).git_origin;
    this.origin = (entity.origin as GitOrigin | null | undefined) ?? hubOrigin ?? null;
    this.hub_published_at = (entity.hub_published_at as string | null | undefined) ?? null;
    this.version_conflicts = entity.version_conflicts ?? [];
    this.last_mode = (entity.last_mode as string | null | undefined) ?? null;
    this.locale = (entity.locale as string | null | undefined) ?? null;
    this.icon_color = (entity.icon_color as string | null | undefined) ?? null;
    this.session_code = (entity.session_code as string | null | undefined) ?? null;
    this.host_member_id = (entity.host_member_id as string | null | undefined) ?? null;
    this.presence = (entity.presence as ProjectMember[] | undefined) ?? [];
    this.stakeholders = entity.stakeholders ?? { rooms: [], profiles: [] };
    this.include_dirs = (entity.include_dirs as string[] | undefined) ?? [];
    this.context_roots = (entity.context_roots as string[] | undefined) ?? [];
    this.context_dir_infos = (entity.context_dir_infos as ProjectContextDirInfo[] | undefined) ?? [];
    this.customization = (entity.customization as ProjectCustomization | undefined) ?? {};
    this.hidden = (entity.hidden as boolean | undefined) ?? false;
    this.scratch = (entity.scratch as boolean | undefined) ?? false;
    this.folderNameMismatch = (entity.folder_name_mismatch as string | null | undefined) ?? null;
  }

  // Land on the project's collaboration/home view at /dock/project/<id>
  // instead of the generic /dock/home/<typeid> fallback APIEntity provides.
  override get dockPointer(): DockPointerData {
    return new DockPointerData(ViewType.PROJECT, this.identifier);
  }

  get searchDockPointer(): DockPointerData {
    return new DockPointerData(ViewType.ASSETS, 'list/all', {
      scope: 'project',
      project_ids: this.id,
    });
  }

  /**
   * Project's ``name`` is sometimes a full path (legacy data); strip to the
   * basename so the UI shows ``foo-project`` rather than
   * ``/Users/alice/Documents/foo-project``. When ``name`` is empty or has no
   * path separators, return null and let the default chain handle it.
   */
  override getDisplayName(): string | null {
    if (!isNonEmptyString(this.name)) return null;
    const parts = this.name.replace(/\\/g, '/').split('/').filter(Boolean);
    if (parts.length <= 1) return null;
    return parts[parts.length - 1] || null;
  }

  /**
   * Invite people to this Project — or, with nobody to invite, publish it.
   *
   * With recipients this is {@link invite}; when the backend could not invite
   * someone, this throws with the backend's own sentence (``invite`` returns every
   * per-person outcome instead).
   */
  override async share(users: ShareInvitee[] = []): Promise<Project> {
    if (!shareRecipients(users).length) return super.share();
    const failure = inviteFailure(await this.invite(users));
    if (failure) throw failure;
    return this;
  }

  /**
   * The hub project whose hosted repo is `repoTypeId` (an asset's `git_origin.repo` when it lives in a hub repo),
   * or null. On the hub an asset row carries no `project_id`: its repository is the link to its project.
   */
  static async forHostedRepo(repoTypeId: string): Promise<Project | null> {
    if (!repoTypeId) return null;
    const found = await Project.query<Project>(
      new QueryRequest({
        type: Project.type,
        query: new QueryFilter({ type: Project.type, match: new ExpressionNode({ hosted_repo: repoTypeId }) }),
        name: 'Project.forHostedRepo',
      }),
    );
    // Exactly one: a filter the server did not apply would answer every project, never a guess at one of them.
    return found.length === 1 ? found[0] : null;
  }

  /**
   * Invite people and whole teams to this Project through the ``share`` action,
   * and return what happened to each person.
   *
   * One ``POST project/<id>/share`` carrying ONLY the share keys
   * (``ShareRequestSpec``: ``recipients``, ``teams``, ``note``). The backend's
   * ``Project.share`` (``flow_sdk/builtin/project.py``) owns the whole
   * orchestration — one hub group grant plus one team conversation per new team,
   * de-duping, skipping the sharer and anyone (or any team) already on the
   * roster, one membership invite plus a 1:1 invite conversation per new
   * person — and answers the canonical Project plus
   * its ``share_result``. ``users`` are emails or hub user ids (bare or
   * ``user-<uuid>``), optionally with a role; the backend decides which by shape.
   *
   * On a Project that already has its hub row (``remote``) the action only
   * invites — a membership grant, with no publish gate (a dirty tree still
   * invites) and no re-publish. On an unpublished one it publishes first.
   */
  /** Attach a room, or a person the user trusts, to this project as a stakeholder; or detach it.
   *  An untrusted person is refused (`UNTRUSTED`). */
  async setStakeholder(
    kind: StakeholderKind,
    entry: { channel: string; address: string; name?: string | null },
    attached = true,
  ): Promise<void> {
    const info = new ActionInfo(attached ? 'stakeholders-attach' : 'stakeholders-detach', Project.type, this.id, 'POST');
    info.bodyParameters = { kind, channel: entry.channel, address: entry.address, name: entry.name ?? undefined };
    const held = await dataManager.callAction<unknown, IStakeholders>(info);
    if (held) dataManager.deepAssign(this, { stakeholders: held });
  }

  /** Whether `address` on `channel` is attached to this project. */
  holdsStakeholder(kind: StakeholderKind, channel: string, address: string): boolean {
    const held = kind === 'room' ? this.stakeholders.rooms : this.stakeholders.profiles;
    return held.some((e) => accountKey(e.channel, e.address) === accountKey(channel, address));
  }

  async invite(users: ShareInvitee[] = [], opts: ProjectInviteOptions = {}): Promise<ShareResult> {
    const info = new ActionInfo('share', this.typeId.type, this.typeId.id, 'POST');
    const note = opts.note?.trim();
    info.bodyParameters = {
      recipients: shareRecipients(users),
      ...(opts.teams?.length ? { teams: opts.teams.map((team) => team.toString()) } : {}),
      ...(note ? { note } : {}),
    };
    const response = await dataManager.callAction<unknown, Record<string, unknown>>(info);
    const { share_result: shareResult, ...entity } = response ?? {};
    this.adoptShareResponse(entity);
    return (
      (shareResult as ShareResult | undefined) ?? {
        invited: [],
        skipped: [],
        failed: [],
        granted_teams: [],
        skipped_teams: [],
        failed_teams: [],
      }
    );
  }

  /**
   * Get the compute node associated with this project
   * @returns The ComputeNode instance or null if none exists
   */
  async getComputeNode(): Promise<ComputeNode | null> {
    if (this.computeNode) {
      return this.computeNode;
    }
    // Hub mode: the hub backend has no local compute node (`get-compute-node`
    // 401s). No node here — callers already treat null as "no compute node".
    if (isHubOnly()) return null;
    const responseComputeNode = await this.get<{ compute_node: any }>('get-compute-node');

    if (!responseComputeNode?.compute_node) {
      return null;
    }
    const computeNode = dataManager.updateEntityFromJson<ComputeNode>(responseComputeNode.compute_node);
    this.computeNode = computeNode;
    return computeNode;
  }

  /**
   * Place this project on a machine — `provider: 'local'` is this computer, a cloud provider a box of its own.
   *
   * A deployment is the whole project at one source (`sourceKind` tag | release | commit, default the project's
   * HEAD commit) with at most one main agent that answers every call on the box (`mainAgentId`, an agent TypeId;
   * omitted = the project's recommendation, `null` = none). Publishing to the hub is implicit. Slow by nature for
   * a cloud box: a taken-on deploy answers with the activity it reports at.
   *
   * `tokenAllocation`: the deployment's own budget; `null` releases it back to the deployer's capped default.
   * `deploymentId`: the placement a refused deploy named — a retry continues it.
   * `values`: values typed for this deploy, `{credential: {variable: value}}`, stored on its placement.
   */
  async deploy(args: ProjectDeployArgs = {}): Promise<ProjectDeployResult> {
    const body = projectDeployBody(args);
    return (await this.post('deploy', Object.keys(body).length ? body : undefined)) as ProjectDeployResult;
  }

  /** Publish the project's files, keeping *keep*'s version of the lines someone else changed too
   *  (`version_conflicts`, or a publish refused as `asset_conflict`). `commitChanges` commits and pushes a git
   *  project's changes first; without it they are refused (`not_committed`). */
  async keepVersion(keep: KeepVersion, { commitChanges = false }: { commitChanges?: boolean } = {}): Promise<void> {
    await this.post('keep-version', { keep, commit_changes: commitChanges });
  }

  /**
   * The deployment this project will have before it has a machine, and whether it is ready — each missing value
   * can be filled or a connection authorized before `deploy`, which is refused (409 `not_ready`) until it is, or
   * until `acceptMissing`.
   */
  async planDeployment(args: ProjectDeployArgs = {}): Promise<AgentPlannedDeployment> {
    const body = projectDeployBody(args);
    return (await this.post('plan_deployment', Object.keys(body).length ? body : undefined)) as AgentPlannedDeployment;
  }

  /** The environment and source a deploy starts on, the environments to offer, and the recommended main agent. */
  async deployDefaults(): Promise<ProjectDeployDefaults> {
    return this.get<ProjectDeployDefaults>('deploy_defaults');
  }

  /** The project's secret store on the hub (`project/<id>/env-var`): the owner and admins write, nobody reads a value. */
  private secretStore(): EntityEnv {
    return new EntityEnv(new TypeId(Project.type, this.id), { hubReflect: true });
  }

  /** The variable names the project's hub store holds a value for. Never a value. */
  async secretNames(): Promise<string[]> {
    return (await this.secretStore().list()).map((row) => row.name);
  }

  /** Write one value into the project's hub store — write-only. `exists`: the name is already set (changed, not created). */
  async setSecret(name: string, value: string, exists: boolean): Promise<void> {
    const store = this.secretStore();
    if (exists) await store.update(name, { value, var_type: EnvVarType.API_KEY });
    else await store.create({ name, value, var_type: EnvVarType.API_KEY });
  }

  /** Copy this computer's values for `names` into the project's hub store. Names come back, never a value. */
  async secretsUseMine(names: string[]): Promise<ProjectSecretsUseMine> {
    const res = await this.post<Partial<ProjectSecretsUseMine> | null>('secrets_use_mine', { names });
    return { copied: res?.copied ?? [], not_here: res?.not_here ?? [], hub_funded: res?.hub_funded ?? [] };
  }

  /**
   * Tell the hub these values changed (`POST project/<id>/credentials-changed`): `all` re-places them on the
   * running machines (paused ones take them at their next start), `new` leaves running machines as they are.
   */
  async credentialsChanged(names: string[], scope: 'all' | 'new'): Promise<void> {
    const info = new ActionInfo('credentials-changed', Project.type, this.id, 'POST');
    info.hubReflect = true;
    info.bodyParameters = { names, scope };
    await dataManager.callAction<unknown, unknown>(info);
  }

  /** What a deployment of this project needs — its credentials plus the main agent's. Names only. */
  async requirements(mainAgentId?: string | null): Promise<AgentRequirement[]> {
    const qs = mainAgentId ? `?main_agent_id=${encodeURIComponent(mainAgentId)}` : '';
    return (await this.get<AgentRequirement[] | null>(`requirements${qs}`)) ?? [];
  }

  /** Does that deployment satisfy each requirement? Names only. */
  async readiness(deploymentId?: string, mainAgentId?: string | null): Promise<AgentReadiness | null> {
    const params = new URLSearchParams();
    if (deploymentId) params.set('deployment_id', deploymentId);
    if (mainAgentId) params.set('main_agent_id', mainAgentId);
    const qs = params.toString();
    return this.get<AgentReadiness | null>(`readiness${qs ? `?${qs}` : ''}`);
  }

  /**
   * Return this Project's stable default Wiki, lazily creating it server-side
   * for Projects that predate the Wiki invariant.
   */
  async getDefaultWiki(): Promise<Wiki> {
    const result = await this.get<IEntity>('default-wiki');
    return dataManager.updateEntityFromJson<Wiki>(result);
  }

  /**
   * Discoverable assets for this project, pre-process (staging picker).
   * Backend `project/{id}/get-assets` — same descriptor shape as
   * `AgenticProcess.getAssets()`, computed server-side (path-scan over
   * user/project/context dirs + scoped spec list). Always bounded; when the
   * scan hit `limit` the response is truncated (long tail should be searched,
   * not listed).
   */
  async getAssets(options?: { types?: string[]; limit?: number }): Promise<AssetScanResult> {
    return Project.getAssetsById(this.typeId.id, options);
  }

  /** Static form for callers without a Project instance (projectless staging → `'@local'`). */
  static async getAssetsById(
    projectId: string,
    options?: { types?: string[]; limit?: number; query?: string },
  ): Promise<AssetScanResult> {
    const actionInfo = new ActionInfo('get-assets', Project.type, projectId, 'GET');
    const queryParameters: Record<string, string | number> = {};
    if (options?.types?.length) queryParameters.types = options.types.join(',');
    if (options?.limit) queryParameters.limit = options.limit;
    // Narrows on the server, before the list is cut at ``limit``.
    if (options?.query?.trim()) queryParameters.query = options.query.trim();
    actionInfo.queryParameters = queryParameters;
    const response = await dataManager.callAction<void, AssetScanResult>(actionInfo);
    return response ?? { assets: [] };
  }

  /**
   * Whether this project's private GitHub repo is shared with its members through
   * the hub (`GET project/<id>/git_share`). Mirrors `Project.git_share`.
   */
  async gitShare(): Promise<GitShare> {
    const info = new ActionInfo('git_share', Project.type, this.typeId.id, 'GET');
    return gitShareFrom(await dataManager.callAction<void, unknown>(info));
  }

  /**
   * Let this project's members clone and push its private GitHub repo through the
   * hub, by project role (`POST project/<id>/git_share`). When GitHub needs a step
   * first the answer says which (`install_required` with `install_url`, or
   * `github_connect_required`); take it and call again. Mirrors `Project.share_git`.
   */
  async shareGit(): Promise<GitShare> {
    const info = new ActionInfo('git_share', Project.type, this.typeId.id, 'POST');
    info.bodyParameters = {};
    return gitShareFrom(await dataManager.callAction<Record<string, never>, unknown>(info));
  }

  /**
   * Stop sharing (`DELETE project/<id>/git_share`): members lose access; their
   * clones and the GitHub repo are untouched. Mirrors `Project.unshare_git`.
   */
  async unshareGit(): Promise<GitShare> {
    const info = new ActionInfo('git_share', Project.type, this.typeId.id, 'DELETE');
    return gitShareFrom(await dataManager.callAction<void, unknown>(info));
  }

  /**
   * What this project has PUBLISHED, joined with local state — the Discover
   * page's read model (`GET project/<id>/published`). Same contract on the hub,
   * where `unpublished` is always `[]`.
   */
  async getPublished(): Promise<PublishedView> {
    const actionInfo = new ActionInfo('published', Project.type, this.typeId.id, 'GET');
    const view = await dataManager.callAction<void, PublishedView | null>(actionInfo);
    return view ?? EMPTY_PUBLISHED_VIEW;
  }

  /**
   * HUB: everything published by the projects the caller can read — the
   * Discover directory (`GET project/published_directory`), newest first, with
   * facets over the whole set. `typeid` / `project` / `type` narrow the rows.
   */
  static async getPublishedDirectory(
    opts: { typeid?: string; project?: string; type?: string } = {},
  ): Promise<PublishedDirectory> {
    const actionInfo = new ActionInfo('published_directory', Project.type, null, 'GET');
    const params: Record<string, string> = {};
    if (opts.typeid) params.typeid = opts.typeid;
    if (opts.project) params.project = opts.project;
    if (opts.type) params.type = opts.type;
    if (Object.keys(params).length) actionInfo.queryParameters = params;
    const directory = await dataManager.callAction<void, PublishedDirectory | null>(actionInfo);
    return directory ?? EMPTY_PUBLISHED_DIRECTORY;
  }

  /** One published row and its publisher, by typeid; null when nobody published it or the caller cannot see it. */
  static async getPublishedAsset(typeid: string): Promise<PublishedAsset | null> {
    const actionInfo = new ActionInfo('published_asset', Project.type, null, 'GET');
    actionInfo.queryParameters = { typeid };
    return dataManager.callAction<void, PublishedAsset | null>(actionInfo);
  }

  /**
   * Drop one manifest row by typeid — for a `missing` row whose asset has no
   * local entity to toggle. Resolves to the typeids still listed.
   */
  async unpublish(typeid: string): Promise<string[]> {
    const actionInfo = new ActionInfo('unpublish', Project.type, this.typeId.id, 'POST');
    actionInfo.bodyParameters = { typeid };
    const result = await dataManager.callAction<{ typeid: string }, { typeids?: string[] }>(actionInfo);
    return result?.typeids ?? [];
  }

  /**
   * HUB: ask the hub to push an install request for one published row to the
   * caller's logged-in desktop(s). `delivered === 0` means no desktop is
   * connected — the caller shows the install snippet instead.
   */
  async requestInstall(typeid: string): Promise<RequestInstallResult> {
    const actionInfo = new ActionInfo('install', Project.type, this.typeId.id, 'POST');
    actionInfo.bodyParameters = { typeid };
    const result = await dataManager.callAction<{ typeid: string }, RequestInstallResult | null>(actionInfo);
    return result ?? { delivered: 0, request_id: '' };
  }

  /**
   * DESK: install one published row (the relayed `InstallRequest`) into THIS
   * project — copy from its origin, index keeping the publisher's id, record in
   * `deps.json`. Refusals reject with the backend message (`exists`, `missing`, …).
   */
  async installPublished(request: InstallRequest, overwrite = false): Promise<InstallPublishedResult> {
    const actionInfo = new ActionInfo('install-published', Project.type, this.typeId.id, 'POST');
    actionInfo.bodyParameters = { request, overwrite };
    const result = await dataManager.callAction<unknown, InstallPublishedResult | null>(actionInfo);
    if (!result) throw new Error('install-published returned no result');
    return result;
  }

  /**
   * The Assets menu for this project: per-type groups with counts, and the same
   * nested under each dependency — recursively, because a dependency
   * that is itself a Project has its own dependencies. Counts accumulate, so
   * a collapsed row already reports its whole subtree.
   *
   * Same action as {@link getAssets} (`project/{id}/get-assets`), menu mode —
   * a sibling method rather than an option, because `getAssets`' flat
   * `AssetDescriptor[]` return is consumed directly by the asset-manager
   * surfaces and must not become a union.
   *
   * READ-ONLY: mints nothing, indexes nothing. A folder whose assets were never
   * indexed counts zero (and its node flags `never_indexed`). Carries no leaves —
   * type rows still load their entities from `/search` on expand.
   *
   * Returns null on a backend that predates menu mode, so callers can fall back.
   */
  async getAssetMenu(options?: ProjectAssetMenuOptions): Promise<ProjectAssetMenu | null> {
    return Project.getAssetMenuById(this.typeId.id, options);
  }

  /** Refresh this project's asset index; omit types to refresh all types. */
  async refresh(types?: string[]): Promise<void> {
    const { systemTools } = await import('../services/system-tools-service');
    const { projectScope } = await import('../utils/scope-filter');
    if (types === undefined) {
      await systemTools.fastScanProject(this.id);
      return;
    }
    for (const type of types) await systemTools.indexType(type, projectScope(this.id));
  }

  /** Static form for callers without a Project instance (mirrors `getAssetsById`). */
  static async getAssetMenuById(
    projectId: string,
    options?: ProjectAssetMenuOptions,
  ): Promise<ProjectAssetMenu | null> {
    const actionInfo = new ActionInfo('get-assets', Project.type, projectId, 'GET');
    // Backend kwarg names on the wire (`max_depth`); the SDK option stays
    // camelCase. Arrays are pre-joined — query values are stringified one by one.
    // `assets=false` skips the flat descriptor scan this caller would discard.
    const queryParameters: Record<string, string | number> = { menu: 'true', assets: 'false' };
    if (options?.types?.length) queryParameters.types = options.types.join(',');
    if (options?.recursive === false) queryParameters.recursive = 'false';
    if (options?.maxDepth != null) queryParameters.max_depth = options.maxDepth;
    actionInfo.queryParameters = queryParameters;
    const response = await dataManager.callAction<void, ProjectAssetMenuResponse>(actionInfo);
    return response?.menu ?? null;
  }

  /**
   * `GitWorkdir` bound to this project's working tree, or null when the
   * project has no working directory or compute node. Null does NOT mean
   * "not a git repo" — that stays the async `isInit()` probe on the result.
   *
   * Mirror of the backend `Project.git_workdir()` (same null semantics).
   */
  async getGitWorkdir(): Promise<GitWorkdir | null> {
    if (!this.fs_storage_mount_path) return null;
    const computeNode = await this.getComputeNode();
    if (!computeNode) return null;
    return new GitWorkdir(this.fs_storage_mount_path, computeNode.id);
  }

  /** Clone/materialize the shared project's portable GitOrigin locally. */
  async setupFromGitOrigin(): Promise<Project> {
    let response: Project | undefined;
    try {
      response = await this.post<Project>('setup-from-git');
    } catch (err: unknown) {
      // The action answers a refused install with a 400 carrying the real
      // reason ("Git clone failed: Repository not found"). Axios throws on the
      // status and its own message is "Request failed with status code 400",
      // which is what the recipient saw — the one sentence that says nothing.
      const ax = err as { response?: { data?: { message?: string } }; message?: string };
      throw new Error(
        ax.response?.data?.message ?? ax.message ?? 'The project could not be set up from its Git origin.',
      );
    }
    // A FAIL envelope on a 200 unwraps to `undefined` rather than throwing.
    if (!response) throw new Error('The project could not be set up from its Git origin.');
    return dataManager.updateEntityFromJson<Project>(response as unknown as Record<string, unknown>);
  }

  /** Adopt the server-computed context fields off a dependency action
   *  response. The backend derives them from the resolved dependencies (it
   *  canonicalizes paths), so the response — not an optimistic local guess —
   *  is the truth. */
  private adoptContext(response: unknown): void {
    const r = response as Partial<Record<keyof ProjectContextPayload, unknown>> | null;
    const strings = (v: unknown) => (v as unknown[]).filter((d): d is string => typeof d === 'string');
    if (Array.isArray(r?.include_dirs)) this.include_dirs = strings(r.include_dirs);
    if (Array.isArray(r?.context_roots)) this.context_roots = strings(r.context_roots);
    if (Array.isArray(r?.context_dir_infos)) {
      this.context_dir_infos = r.context_dir_infos.filter(
        (item): item is ProjectContextDirInfo =>
          !!item && typeof item === 'object' && typeof (item as ProjectContextDirInfo).path === 'string',
      );
    }
  }

  /** Every dependency declared in this project's `flow.json`, as it stands on
   *  this machine, plus the warnings (required, not here, not dismissed). Never
   *  fetches: a dependency not on this machine yet reads `missing`. Nor waits for
   *  the resolve opening the project started: it answers `resolving` meanwhile, and
   *  {@link onProjectDependenciesChanged} fires when that ended. */
  dependencies(options: { asset?: string; declarers?: boolean } = {}): Promise<ProjectDependencies> {
    // Every surface showing a project's dependencies mounts with it, so a project switch asked
    // twice at once; identical calls in flight share one request.
    const key = `${this.id} ${options.asset ?? ''} ${options.declarers ? 1 : 0}`;
    const open = dependencyReads.get(key);
    if (open) return open;
    const request = this.readDependencies(options).finally(() => {
      if (dependencyReads.get(key) === request) dependencyReads.delete(key);
    });
    dependencyReads.set(key, request);
    return request;
  }

  private async readDependencies(options: { asset?: string; declarers?: boolean }): Promise<ProjectDependencies> {
    const { declarers, ...params } = options;
    const response = await this.get<(Partial<ProjectDependencies> & Partial<ProjectContextPayload>) | null>(
      'dependencies',
      { ...params, now: '1', ...(declarers ? { declarers: '1' } : {}) },
    );
    // The listing carries the project's resolved context: a background add lands here.
    this.adoptContext(response);
    if (response?.resolving) answeredMidResolve.add(this.id);
    return {
      dependencies: response?.dependencies ?? [],
      warnings: response?.warnings ?? [],
      resolving: response?.resolving === true,
      ...(declarers ? { declarers: response?.declarers ?? [] } : {}),
    };
  }

  /** Sources this project can offer to the asset, identified independently of display names. */
  async dependencyCandidates(asset: string): Promise<string[]> {
    const response = await this.get<{ source_typeids: string[] }>('dependency-candidates', { asset });
    return response?.source_typeids ?? [];
  }

  /** Read-only preview of the asset's current declarations plus candidate additions. */
  async previewDependencies(
    asset: string,
    sources: string[],
  ): Promise<Pick<ProjectDependencies, 'dependencies' | 'warnings'>> {
    const response = await this.post<Pick<ProjectDependencies, 'dependencies' | 'warnings'> | null>(
      'preview-dependencies',
      { asset, sources },
    );
    if (!response) throw new Error('Could not preview dependencies');
    return response;
  }

  /** Declare a dependency in `flow.json` and resolve it. `source` is an id
   *  (`<type>-<uuid>` / `<kind>.id.<uuid>`), a `git+<url>#<branch>`,
   *  `hub:<project-id>` or `file:<path>` string — or a plain local folder (a
   *  folder inside a git checkout is written as its repo) or a bare git URL.
   *  `path` points at a sub-folder of the source; `optional` files it under
   *  `optionalDependencies` (and installs it now); `local` keeps it on this device
   *  only — written to no file of the project; `label` / `description` are
   *  the entry's human-friendly name; `asset` (a TypeId) declares it in that
   *  asset's own `flow.json` (ids only). Rejects with the backend's message on a
   *  bad source. */
  async addDependency(
    source: string,
    options: {
      name?: string;
      path?: string;
      optional?: boolean;
      local?: boolean;
      label?: string;
      description?: string;
      asset?: string;
    } = {},
  ): Promise<DependencyState> {
    return this.changingDependencies(async () => {
      const response = await this.post<({ dependency: DependencyState } & ProjectContextPayload) | null>(
        'add-dependency',
        { source, ...options },
      );
      this.adoptContext(response);
      if (!response?.dependency) throw new Error('add-dependency returned no dependency');
      // The backend fetches, indexes and loads it in the background — announce it once that lands.
      if (!options.asset) this.announceWhenResolved(response.dependency.name);
      else for (const listener of dependencyLoadListeners) listener(response.dependency, this.id);
      return response.dependency;
    });
  }

  /** Tell the load listeners once the background add of `name` ended. Asks when the add's own change is told
   *  (right after this) and again when the resolve ends, so it shares the read every other listener starts. */
  private announceWhenResolved(name: string): void {
    let told = false;
    const off = onProjectDependenciesChanged(this.id, () => {
      void this.dependencies().then(
        ({ dependencies, resolving }) => {
          if (resolving || told) return;
          told = true;
          off();
          const dependency = dependencies.find((d) => d.name === name && !d.via);
          if (dependency) for (const listener of dependencyLoadListeners) listener(dependency, this.id);
        },
        (err) => console.warn('[project] dependency announce failed', err),
      );
    });
  }

  /** Run a dependency verb, then tell every listener for this project
   *  (see {@link onProjectDependenciesChanged}) — whether it worked or not. */
  private async changingDependencies<T>(run: () => Promise<T>): Promise<T> {
    try {
      return await run();
    } finally {
      notifyDependenciesChanged(this.id);
    }
  }

  /** Drop a dependency from `flow.json`. The folder on disk is left alone. */
  async removeDependency(name: string, options: { asset?: string } = {}): Promise<DependencyState[]> {
    return this.changingDependencies(async () => {
      const response = await this.post<({ dependencies: DependencyState[] } & ProjectContextPayload) | null>(
        'remove-dependency',
        { name, ...options },
      );
      this.adoptContext(response);
      return response?.dependencies ?? [];
    });
  }

  /** Edit a declared dependency in place — only the fields given change. Never fetches. */
  async updateDependency(
    name: string,
    patch: { source?: string; optional?: boolean; label?: string; description?: string },
  ): Promise<DependencyState[]> {
    return this.changingDependencies(async () => {
      const response = await this.post<({ dependencies: DependencyState[] } & ProjectContextPayload) | null>(
        'update-dependency',
        { name, ...patch },
      );
      this.adoptContext(response);
      return response?.dependencies ?? [];
    });
  }

  /** Fetch / clone every required dependency that is missing (`update` also
   *  pulls the ones already here). */
  async resolveDependencies(options: { update?: boolean; only?: string } = {}): Promise<DependencyState[]> {
    return this.changingDependencies(async () => {
      const response = await this.post<({ dependencies: DependencyState[] } & ProjectContextPayload) | null>(
        'resolve-dependencies',
        options.update ? { update: true, ...(options.only && { only: options.only }) } : undefined,
      );
      this.adoptContext(response);
      return response?.dependencies ?? [];
    });
  }

  /** Let the hooks and local servers of plugin package `name` start by themselves on this machine. */
  async turnOnPlugin(name: string): Promise<void> {
    await this.changingDependencies(() => this.post('turn-on-plugin', { name }));
  }

  /** Bring in an OPTIONAL dependency — optional ones are never fetched on their own. */
  async installDependency(name: string): Promise<DependencyState> {
    return this.changingDependencies(async () => {
      const response = await this.post<({ dependency: DependencyState } & ProjectContextPayload) | null>(
        'install-dependency',
        { name },
      );
      this.adoptContext(response);
      if (!response?.dependency) throw new Error('install-dependency returned no dependency');
      for (const listener of dependencyLoadListeners) listener(response.dependency, this.id);
      return response.dependency;
    });
  }

  /** Stop warning about a missing required dependency until Flowpad restarts
   *  (the dismissal is backend memory, not a setting). */
  async dismissDependencyWarning(name: string): Promise<void> {
    await this.changingDependencies(() => this.post('dismiss-dependency-warning', { name }));
  }

  /** Add a help desk's repo as a dependency and report the desk it carries.
   *
   * Adds through the same path as `addDependency` — a desk is adopted by
   * being a dependency, not by a separate mechanism — and adds the answer
   * the UI cannot work out for itself: which desk arrived, whether it is the
   * one that will actually serve, and where its portal is.
   *
   * Read `outcome` before saying anything to the user; see
   * {@link AdoptHelpdeskOutcome}. Returns a summary rather than the whole
   * project, so `include_dirs` on this entity is NOT refreshed — refetch the
   * project if a surface renders its dependencies. */
  async adoptHelpdeskFromGit(url: string, branch: string = '', optional: boolean = true): Promise<AdoptHelpdeskResult> {
    return this.changingDependencies(() =>
      this.post<AdoptHelpdeskResult>('adopt-helpdesk-from-git', { url, branch, optional }),
    );
  }

  /** Name (or, with null, clear) the asset the Home button opens. Written into
   *  the project manifest (`project_manifest.json`), so it travels with the
   *  repo. The backend refuses an asset outside this project and its direct
   *  dependencies. Returns the home page as now declared. */
  async setHomePage(typeid: string | null): Promise<{ home_page: string | null }> {
    return this.post<{ home_page: string | null }>('set-home-page', { typeid: typeid ?? '' });
  }

  /** Replace the env files this project's credentials read besides the root `.env.local`
   *  (project-relative paths, read in order, never written). Written into the project
   *  manifest, so it travels with the repo. The backend refuses a path outside the project.
   *  Returns the list as now declared. */
  async setEnvFiles(paths: string[]): Promise<{ env_files: string[] }> {
    return this.post<{ env_files: string[] }>('set-env-files', { paths });
  }

  /** Select the browser this computer's sessions use (a browser's id; "" selects none). Saved
   *  on this instance, for every project. */
  async setBrowser(browser: SessionBrowser): Promise<{ browser: SessionBrowser }> {
    return this.post<{ browser: SessionBrowser }>('set-browser', { browser });
  }

  /** Turn browser control on or off on this computer; sessions that already launched keep theirs. */
  async setBrowserControl(on: boolean): Promise<{ control: boolean }> {
    return this.post<{ control: boolean }>('browser-control', { on });
  }

  /** The person's order for one session (a browser's id; `NO_BROWSER` removes its browser; "" gives the
   *  choice back to the selected one): its tab's page opens there now, its tools follow at its next launch. */
  async selectBrowser(processId: string, browser: SessionBrowser): Promise<{ browser: SessionBrowser }> {
    return this.post<{ browser: SessionBrowser }>('select-browser', { process_id: processId, browser });
  }

  /** Bring a browser's window up — on `url` when given (the page already open on that site is shown, not
   *  opened again); with `setup`, on its setup page (names it, marks it with its id). `front: false` starts
   *  Flowpad's own browser without taking focus. `tab`: the `BrowserTab` target to show (a channel's own tab). */
  async openBrowser(browser: string, setup = false, url = '', front = true, tab = '') {
    return this.post<{ browser: string; opened: boolean; url?: string }>('browser-open', { browser, setup, url, front, tab });
  }

  /** Make a browser of Flowpad's own on this computer, with an empty profile of its own. It is not opened and
   *  not selected. `app`: the browser app it runs (`chrome`, `edge`…); none: the one Flowpad's own runs. */
  async createBrowser(name: string, app = ''): Promise<{ browser: IBrowser }> {
    return this.post<{ browser: IBrowser }>('browser-create', { name, app });
  }

  /** Delete a browser made with `createBrowser`: closed, and its profile with the sign-ins in it gone for good. */
  async deleteBrowser(browser: string): Promise<{ browser: string }> {
    return this.post<{ browser: string }>('browser-delete', { browser });
  }

  /** Call `handler` whenever `browserStatus` must be read again, whoever made the change — a menu, another
   *  window, a script. A window the person closes by hand is the one change nothing can say. */
  static onBrowsersChanged(handler: () => void): () => void {
    return onNews(BROWSERS_CHANGED_TAG, handler);
  }

  /** What a person calls a browser on this computer; "" goes back to its profile's name. */
  async renameBrowser(browser: string, name: string): Promise<{ browser: string; name: string }> {
    return this.post<{ browser: string; name: string }>('browser-name', { browser, name });
  }

  /** Take a browser off this computer's list, or put it back. Nothing is uninstalled. */
  async hideBrowser(browser: string, hidden: boolean): Promise<{ browser: string; hidden: boolean }> {
    return this.post<{ browser: string; hidden: boolean }>('browser-hidden', { browser, hidden });
  }

  /** Forget all this computer knows about a browser: it is set up again from scratch. */
  async resetBrowser(browser: string): Promise<{ browser: string }> {
    return this.post<{ browser: string }>('browser-reset', { browser });
  }

  /** This computer's browsers, the selected one, and the browser a session has (with its last
   *  browser call), or why it has none. */
  async browserStatus(processId?: string): Promise<BrowserStatus> {
    const qs = processId ? `?process_id=${encodeURIComponent(processId)}` : '';
    return this.get<BrowserStatus>(`browser-status${qs}`);
  }

  /** The hub projects this desktop has never seen (`POST new-cloud-projects`), mirrored
   *  locally as file-less rows — each as the `?action=open` set-up link's params. */
  static async newFromHub(): Promise<NewCloudProjectLink[]> {
    const actionInfo = new ActionInfo('new-cloud-projects', null, null, 'POST');
    const data = await dataManager.callAction<void, { projects?: NewCloudProjectLink[] }>(actionInfo);
    return data?.projects ?? [];
  }

  /** Bring what the project's other members published into its folder on this computer (`POST project/<id>/update-files`).
   *  Answers once the files are there and indexed; `false` when nothing came. */
  static async updateFiles(projectId: string): Promise<boolean> {
    const info = new ActionInfo('update-files', Project.type, projectId, 'POST');
    const data = await dataManager.callAction<undefined, { updated?: boolean }>(info);
    return data?.updated === true;
  }

  /** Mirror a hub project this desktop holds no row for under `name`, and set it up
   *  (`POST project/<id>/install-from-hub`) — the answer to a {@link newFromHub} link
   *  whose own name is taken here. Rejects with the 409 `project_name_conflict`
   *  envelope when `name` is taken too. */
  static async installFromHub(projectId: string, name: string): Promise<Project | null> {
    const actionInfo = new ActionInfo('install-from-hub', Project.type, projectId, 'POST');
    actionInfo.bodyParameters = { name };
    const data = await dataManager.callAction<{ name: string }, Partial<Project>>(actionInfo);
    return data ? new Project(data) : null;
  }

  /** Is this project ready here (`GET project/<id>/setup-requirements`)? Static: callers hold an id. */
  /** Fetch the remotes of the clones Flowpad made and of Local packages, so each dependency's `behind` is current, and
   *  tell the dependency listeners when that found something (a checkout behind its remote, or a
   *  pull that failed). Fetching only ever moves `behind` up, so a clean answer changes nothing a
   *  listener shows — announcing it anyway made every project open read its dependencies twice.
   *  Git does the work off the backend's event loop; callers fire it and go on (`void`). Never throws. */
  static async checkDependencyUpdates(projectId: string): Promise<DependencyState[]> {
    if (isHubOnly()) return []; // the clones are a desktop's
    let dependencies: DependencyState[];
    try {
      const actionInfo = new ActionInfo('check-dependency-updates', Project.type, projectId, 'POST');
      const response = await dataManager.callAction<void, { dependencies: DependencyState[] }>(actionInfo);
      dependencies = response?.dependencies ?? [];
    } catch (err) {
      console.warn('[project] dependency update check failed', err);
      return [];
    }
    if (dependencies.some((dep) => (dep.behind ?? 0) > 0 || dep.pull_error)) notifyDependenciesChanged(projectId);
    return dependencies;
  }

  static async setupRequirements(
    projectId: string,
    { includeReady = false }: { includeReady?: boolean } = {},
  ): Promise<ProjectReadiness | null> {
    const actionInfo = new ActionInfo('setup-requirements', Project.type, projectId, 'GET');
    // The setup page also wants what is set up and each step's node; the footer's poll does not.
    if (includeReady) actionInfo.queryParameters = { include_ready: 'true' };
    return (await dataManager.callAction<void, ProjectReadiness>(actionInfo)) ?? null;
  }

  /** Start the setup wizard on the backend (`POST project/<id>/setup`); its questions come to this
   *  app. Answers at once with the run's address, which a screen claims (`claimAskRun`). */
  static async startSetup(projectId: string, root = ''): Promise<string> {
    const actionInfo = new ActionInfo('setup', Project.type, projectId, 'POST');
    // `root`: set up one node of the project's setup tree (a web app, a source) and what it needs.
    if (root) actionInfo.bodyParameters = { root };
    const data = await dataManager.callAction<{ root: string } | void, { run: string }>(actionInfo);
    return data?.run ?? '';
  }

  /** Skip a requirement of the setup (`POST project/<id>/setup-skip`): `local` marks its record on this machine;
   *  `always` removes its asset from the project and stages that in git. A dependency is the project's typeid and
   *  its `name`. A connection also identifies its `group`, including '' for the default. */
  static async skipSetup(
    projectId: string,
    typeid: string,
    scope: ProjectSetupSkipScope = 'local',
    options: { name?: string; group?: string; note?: string } = {},
  ): Promise<ProjectReadiness | null> {
    const actionInfo = new ActionInfo('setup-skip', Project.type, projectId, 'POST');
    actionInfo.bodyParameters = {
      typeid,
      scope,
      name: options.name ?? '',
      group: options.group,
      note: options.note ?? '',
    };
    return (await dataManager.callAction<Record<string, string>, ProjectReadiness>(actionInfo)) ?? null;
  }

  /** Stop the setup run going here (`POST project/<id>/setup-stop`): its commands killed, its question withdrawn.
   *  Starting again resumes. Answers whether a run was stopped. */
  static async stopSetup(projectId: string, root = ''): Promise<boolean> {
    const actionInfo = new ActionInfo('setup-stop', Project.type, projectId, 'POST');
    if (root) actionInfo.bodyParameters = { root };
    const data = await dataManager.callAction<{ root: string } | void, { stopped: boolean }>(actionInfo);
    return data?.stopped ?? false;
  }

  /** Turn one of the project's automations on or off on THIS machine (`POST project/<id>/setup-automation`) —
   *  never in its file. Answers with the readiness that follows. */
  static async decideAutomation(projectId: string, typeid: string, on: boolean): Promise<ProjectReadiness | null> {
    const actionInfo = new ActionInfo('setup-automation', Project.type, projectId, 'POST');
    actionInfo.bodyParameters = { typeid, on };
    return (await dataManager.callAction<Record<string, unknown>, ProjectReadiness>(actionInfo)) ?? null;
  }

  /** Undo a local skip (`POST project/<id>/setup-unskip`). Answers with the readiness that follows. */
  static async unskipSetup(
    projectId: string,
    typeid: string,
    name = '',
    group?: string,
  ): Promise<ProjectReadiness | null> {
    const actionInfo = new ActionInfo('setup-unskip', Project.type, projectId, 'POST');
    actionInfo.bodyParameters = { typeid, name, group };
    return (await dataManager.callAction<Record<string, string>, ProjectReadiness>(actionInfo)) ?? null;
  }

  /** Every process of every app of the project here (`GET project/<id>/app-ports`): its declared port, its live
   *  port and its state. */
  static async appPorts(projectId: string): Promise<ProjectAppPort[]> {
    const actionInfo = new ActionInfo('app-ports', Project.type, projectId, 'GET');
    const data = await dataManager.callAction<void, { ports: ProjectAppPort[] }>(actionInfo);
    return data?.ports ?? [];
  }

  /** Stop an app of the project on this machine, whoever started it (`POST project/<id>/app-stop`); `restart`
   *  starts it again on its port. Answers whether it worked, and why not. */
  static async stopApp(
    projectId: string,
    app: string,
    restart = false,
    wait = false,
  ): Promise<{ ok: boolean; detail: string }> {
    const actionInfo = new ActionInfo('app-stop', Project.type, projectId, 'POST');
    actionInfo.bodyParameters = { app, restart, ...(wait ? { wait } : {}) };
    const data = await dataManager.callAction<
      { app: string; restart: boolean; wait?: boolean },
      { apps: { ok: boolean; detail: string }[] }
    >(actionInfo);
    return data?.apps?.[0] ?? { ok: false, detail: `no app named ${app}` };
  }

  /** The setup run's state (`GET project/<id>/setup-run`). */
  /** `GET project/<id>/status?parts=` — the stored status, at once. Every asked part that is missing, old or
   *  stale starts refreshing behind the answer and arrives as a push of the project row. */
  static async status(projectId: string, parts: string[] = []): Promise<ProjectStatus | null> {
    const actionInfo = new ActionInfo('status', Project.type, projectId, 'GET');
    if (parts.length) actionInfo.queryParameters = { parts: parts.join(',') };
    return (await dataManager.callAction<void, ProjectStatus>(actionInfo)) ?? null;
  }

  static async setupRun(projectId: string, root = ''): Promise<ProjectSetupRun | null> {
    const actionInfo = new ActionInfo('setup-run', Project.type, projectId, 'GET');
    if (root) actionInfo.queryParameters = { root };
    return (await dataManager.callAction<void, ProjectSetupRun>(actionInfo)) ?? null;
  }

  /** Send this project's files to its cloud repository (`POST project/<id>/share {via: hub_repo}`),
   *  so another machine or a sandbox can check it out with nothing but a cloud sign-in. Linked
   *  first when it is not yet; sent again on every call. Throws with the backend's reason. */
  async publishFiles(): Promise<void> {
    const actionInfo = new ActionInfo('share', Project.type, this.id, 'POST');
    actionInfo.bodyParameters = { via: 'hub_repo' };
    try {
      await dataManager.callAction<{ via: string }, unknown>(actionInfo);
    } catch (err: unknown) {
      const ax = err as { response?: { data?: { message?: string } }; message?: string };
      throw new Error(ax.response?.data?.message ?? ax.message ?? "The project's files could not be sent.");
    }
  }

  /** A launched project, present and checked out on THIS machine (`POST project/<id>/launch-ensure`):
   *  mirrored from the hub when there is no row, materialized from its origin when there is no
   *  checkout, returned as is otherwise. Throws with the backend's reason. */
  static async launchEnsure(projectId: string): Promise<Project> {
    const actionInfo = new ActionInfo('launch-ensure', Project.type, projectId, 'POST');
    actionInfo.bodyParameters = {};
    let data: Record<string, unknown> | undefined;
    try {
      data = await dataManager.callAction<Record<string, never>, Record<string, unknown>>(actionInfo);
    } catch (err: unknown) {
      const ax = err as { response?: { data?: { message?: string } }; message?: string };
      // No response at all is this machine's own FlowPad not answering — starting up, or busy —
      // and the transport's "Network Error" says nothing a person can act on.
      if (!ax.response) throw new Error("FlowPad on this machine didn't answer. It may still be starting; try again.");
      throw new Error(ax.response.data?.message ?? ax.message ?? 'The project could not be set up here.');
    }
    if (!data) throw new Error('The project could not be set up here.');
    return dataManager.updateEntityFromJson<Project>(data);
  }

  /** Invoke Load. Setup only executes after explicit approval. */
  static async load(
    projectId: string,
    options: { approved?: boolean; asset?: string; display?: string } = {},
  ): Promise<ProjectLoadResult> {
    const actionInfo = new ActionInfo('load', Project.type, projectId, 'POST');
    actionInfo.bodyParameters = { approved: false, ...options };
    const result = await dataManager.callAction<typeof actionInfo.bodyParameters, ProjectLoadResult>(actionInfo);
    if (!result) throw new Error('Project load returned no result');
    notifyProjectLoad(result);
    return result;
  }

  /** Read lifecycle progress without invoking Load again. */
  static async loadState(projectId: string, asset?: string): Promise<ProjectLoadResult | null> {
    const actionInfo = new ActionInfo('load-state', Project.type, projectId, 'GET');
    if (asset) actionInfo.queryParameters = { asset };
    const result = (await dataManager.callAction<void, ProjectLoadResult>(actionInfo)) ?? null;
    notifyProjectLoad(result);
    return result;
  }

  /** Phase one of an open: the app's last READY verdict, only while it still answers where it runs —
   *  else null (load it). Never starts anything. */
  static async validateLoad(projectId: string, asset: string, display = ''): Promise<ProjectLoadResult | null> {
    const actionInfo = new ActionInfo('load-state', Project.type, projectId, 'GET');
    actionInfo.queryParameters = { asset, validate: 'true', ...(display ? { display } : {}) };
    return (await dataManager.callAction<void, ProjectLoadResult>(actionInfo)) ?? null;
  }

  /** The declared home page resolved to its asset (`GET project/<id>/home-page`),
   *  or nulls when it names nothing of this project's. Static for the loaders,
   *  which hold only the project id. */
  static async openHomePage(projectId: string): Promise<ProjectHomePage> {
    const actionInfo = new ActionInfo('home-page', Project.type, projectId, 'GET');
    return (await dataManager.callAction<void, ProjectHomePage>(actionInfo)) ?? { asset: null, type: null };
  }

  /** The TypeId a home-page declaration (a TypeId or a `./path`) names in this
   *  checkout (`GET project/<id>/home-page-typeid`), or null. Resolve only: unlike
   *  {@link openHomePage} it never loads the project. The backend owns the path
   *  rule (relative to this checkout, contained in it). */
  static async resolveHomePageTypeId(projectId: string, reference: string): Promise<string | null> {
    const actionInfo = new ActionInfo('home-page-typeid', Project.type, projectId, 'GET');
    actionInfo.queryParameters = { reference };
    return (await dataManager.callAction<void, { typeid: string | null }>(actionInfo))?.typeid ?? null;
  }

  /** Get-or-create the `Folder` entity for a directory, WITHOUT declaring it as
   *  a dependency. Folder ids are deterministic (a Folder's id is its origin
   *  key), so this is a safe get-or-create: it never links, never indexes, and
   *  returns the same typeid for the same directory forever. Use it when a
   *  surface needs an entity for a directory the user is merely browsing (e.g.
   *  the Assets header's Share); use `addDependency` when the folder should
   *  actually join the project's context. */
  async folderForPath(path: string): Promise<{ typeid: string; path: string; origin_kind: string | null }> {
    return this.post('folder-for-path', { path });
  }

  async setupComputeNode(options?: { gitOrigin?: GitOrigin | null }): Promise<ComputeNode | null> {
    const actionInfo = new ActionInfo('initialize', Project.type, this.typeId.id, 'POST');
    actionInfo.bodyParameters = {
      ...(options?.gitOrigin && { gitOrigin: options.gitOrigin }),
    };
    const response = await dataManager.callAction<typeof actionInfo.bodyParameters, { compute_node: any }>(actionInfo);

    if (!response || !response.compute_node) {
      return null;
    }

    const computeNode = dataManager.updateEntityFromJson<ComputeNode>(response.compute_node);
    return computeNode;
  }

  /**
   * Add an artifact to this project
   * @param artifactData - The artifact data to create
   * @returns The created Artifact instance
   */
  async addArtifact(artifactData: Partial<IArtifact>): Promise<Artifact> {
    const artifact = new Artifact({
      ...artifactData,
      project_id: this.id,
    });

    // Save the artifact with this project as the scope
    await artifact.save(this.typeId);

    return artifact;
  }

  /**
   * Delete an artifact from this project
   * @param artifactId - The ID of the artifact to delete
   * @returns True if deletion was successful
   */
  async deleteArtifact(artifactId: string): Promise<boolean> {
    const typeId = new TypeId(Artifact.type, artifactId);
    const artifact = await dataManager.getByTypeId<Artifact>(typeId);
    if (!artifact) {
      throw new Error(`Artifact with ID ${artifactId} not found`);
    }

    await artifact.delete();
    return true;
  }

  /**
   * Get all artifacts for this project
   * @returns Array of Artifact instances
   */
  async getArtifacts(): Promise<Artifact[]> {
    const query = new QueryRequest({
      type: Artifact.type,
      scope: [this.typeId],
    });

    const results = await dataManager.query<Artifact>(query);
    return results;
  }

  /**
   * Setup desktop environment connections for this project.
   * Links the project to @local workspace, @local agent, and @local compute node.
   * Should be called after creating/opening a project in desktop mode.
   * @returns Object containing the connected workspace, agent, and compute_node
   */
  async setupForDesktop(): Promise<{
    workspace: Workspace | null;
    agent: SubAgent | null;
    compute_node: ComputeNode | null;
  }> {
    // Hub mode: there is no desktop to wire to — no @local workspace, no
    // @local compute node — and the hub backend doesn't serve the action at
    // all (`project/<id>/setup-for-desktop` → 400 "Post not supported for this
    // path"), which used to make every create-project flow throw after the
    // project was already saved. Same shape as `activateById`/`getComputeNode`:
    // a desk-only step is a no-op on the hub, not an error.
    if (isHubOnly()) return { workspace: null, agent: null, compute_node: null };
    const actionInfo = new ActionInfo('setup-for-desktop', Project.type, this.typeId.id, 'POST');
    const response = await dataManager.callAction<
      void,
      {
        workspace: Workspace | null;
        agent: SubAgent | null;
        compute_node: ComputeNode | null;
      }
    >(actionInfo);

    return response || { workspace: null, agent: null, compute_node: null };
  }

  /** POST /graph/project/<id>/activate — stamp `last_active_at` (server clock,
   *  epoch-ms) via the generic `activate` action. Fired FIRE-AND-FORGET by
   *  `dataContext.setContextEntityTypeId` whenever the current project
   *  actually switches (the choke point every open-project path funnels
   *  through); the project pickers sort by it (recency wins over session
   *  `modified_at`). Static form mirrors `Tab.activateById`. */
  static async activateById(id: string): Promise<void> {
    // Hub mode: `project/<id>/activate` 401s on the hub backend. This is a
    // fire-and-forget recency stamp — safely a no-op when unavailable.
    if (isHubOnly()) return;
    const info = new ActionInfo('activate', Project.type, id, 'POST');
    await dataManager.callAction<undefined, unknown>(info);
  }

  // ── Collaboration overlay (merged from CollaborationSpace) ───────────────

  /** True when the given member is the host on this project's collaboration. */
  isHost(memberId?: string): boolean {
    const local = memberId ?? (typeof window !== 'undefined' ? getOrCreateLocalMemberId() : '');
    return !!this.host_member_id && local === this.host_member_id;
  }

  /** True when the member's last_seen_at is within `windowMs` of now. */
  isMemberOnline(memberId: string, windowMs: number = 30_000): boolean {
    const m = this.presence.find((x) => x.member_id === memberId);
    if (!m || !m.last_seen_at) return false;
    const t = Date.parse(m.last_seen_at);
    if (Number.isNaN(t)) return false;
    return Date.now() - t < windowMs;
  }

  /** Shareable URL — `<origin>/join/<CODE>`. Empty if no code yet. */
  get joinUrl(): string {
    if (typeof window === 'undefined' || !this.session_code) return '';
    return `${window.location.origin}/join/${this.session_code}`;
  }

  /**
   * Ensure this project has a collaboration code + host. Idempotent.
   * If there's no code yet, generates one, marks the caller as host, seeds
   * them as the first member. Returns the (updated) project.
   */
  async ensureCollaborationCode(hostName: string, hostMemberId?: string): Promise<Project> {
    const memberId = hostMemberId ?? getOrCreateLocalMemberId();
    const info = new ActionInfo('ensure-collaboration-code', Project.type, this.typeId.id, 'POST');
    info.bodyParameters = { host_name: hostName, host_member_id: memberId };
    const result = await dataManager.callAction<{ host_name: string; host_member_id: string }, Partial<Project>>(info);
    if (result) {
      if (result.session_code !== undefined) this.session_code = result.session_code ?? null;
      if (result.host_member_id !== undefined) this.host_member_id = result.host_member_id ?? null;
      if (Array.isArray(result.presence)) this.presence = result.presence as ProjectMember[];
    }
    return this;
  }

  /** Register/refresh the caller as a project collaboration member. */
  async joinCollaboration(memberId: string, name: string): Promise<ProjectMember | null> {
    const info = new ActionInfo('join-collaboration', Project.type, this.typeId.id, 'POST');
    info.bodyParameters = { member_id: memberId, name };
    const result = await dataManager.callAction<{ member_id: string; name: string }, Partial<Project>>(info);
    if (result && Array.isArray(result.presence)) {
      this.presence = result.presence as ProjectMember[];
    }
    return this.presence.find((m) => m.member_id === memberId) ?? null;
  }

  /** Presence ping — bumps last_seen_at on the backend. */
  async heartbeatCollaboration(memberId: string): Promise<ProjectMember[] | null> {
    const info = new ActionInfo('heartbeat-collaboration', Project.type, this.typeId.id, 'POST');
    info.bodyParameters = { member_id: memberId };
    const result = await dataManager.callAction<{ member_id: string }, { ok: boolean; presence: ProjectMember[] }>(
      info,
    );
    if (result && Array.isArray(result.presence)) {
      this.presence = result.presence;
      return result.presence;
    }
    return null;
  }

  /**
   * Permanently delete this project and everything that belongs to it:
   * every indexed record whose ``project_id`` is this project (DB row + FTS +
   * wiki edges + on-disk record shadow + records_data bundle) and the project's
   * own record. Irreversible.
   * Native worker chat history is deleted by default (`deleteChats: false` keeps it).
   * The project folder on disk — the user's own files — is kept unless
   * `deleteFolder: true` asks for it.
   */
  async deleteWithChildren(options: { deleteChats?: boolean; deleteFolder?: boolean } = {}): Promise<{
    project_id: string;
    deleted_children: number;
  } | null> {
    // The old positional form `deleteWithChildren(false)` would destructure to the
    // defaults and delete the chats it asked to keep: refuse it outright.
    if (typeof options !== 'object' || options === null) {
      throw new TypeError('deleteWithChildren takes { deleteChats, deleteFolder }');
    }
    const { deleteChats = true, deleteFolder = false } = options;
    return await this.post<{ project_id: string; deleted_children: number }>('delete-with-children', {
      delete_chats: deleteChats,
      delete_folder: deleteFolder,
    });
  }

  /**
   * Resolve a filesystem path (cwd / workdir) → the owning Project by
   * longest-prefix match on `fs_storage_mount_path`.
   *
   * The single cross-worker, cross-platform FE primitive for "which project
   * owns this path" — used by both `resolveProjectContext` (loader active-project
   * resolution) and `Tab.getFromDockPointer` (tab project denormalization), so a
   * claude/codex/copilot session, shell, or agentic-process target whose entity
   * lacks `project_id` still resolves to the same real Project entity. Returns
   * the matched Project, or null when no project contains the path.
   */
  static async getProjectByPath(path: string | null | undefined): Promise<Project | null> {
    if (!path) return null;
    const { lazyAssets, LazyAsset } = await import('../lazy');
    const projects = await lazyAssets.load(LazyAsset.Projects);
    const candidates = projects.filter((p) => p.fs_storage_mount_path && path.startsWith(p.fs_storage_mount_path));
    return (
      candidates.sort((a, b) => (b.fs_storage_mount_path?.length ?? 0) - (a.fs_storage_mount_path?.length ?? 0))[0] ??
      null
    );
  }

  /**
   * Resolve a shareable session_code → project. Used by the join flow.
   * Uses a dedicated FastAPI route at /api/v1/project/resolve/{code}.
   */
  static async resolveByCode(code: string): Promise<ResolveProjectResult | null> {
    const normalized = (code ?? '').toUpperCase().trim();
    if (!normalized) return null;
    try {
      // /project/resolve returns the resource shape directly (no {status,data}
      // envelope). Wrap the raw body in {data} so apiClient's interceptor
      // (`.data.data`) yields the parsed payload — same approach as
      // dataManager.callAction for raw responses.
      return await getRaw<ResolveProjectResult>(`/project/resolve/${encodeURIComponent(normalized)}`);
    } catch {
      return null;
    }
  }

  /**
   * Clone a git URL into the desktop workspace and materialize a Project.
   * The wire contract is GitOrigin; URL/branch inputs are converted locally.
   * Dispatches to the compute_node `create-project-from-git` action.
   *
   * Returns one of:
   *   { kind: 'ok', project }                          — clone succeeded
   *   { kind: 'collision', suggestedName, attemptedName } — folder existed
   *   { kind: 'error', message }                        — clone or network failure
   */
  static async createFromGitUrl(
    computeNodeId: string,
    projectUrl: string,
    targetName?: string,
    branch?: string,
    workspaceId?: string,
  ): Promise<
    | { kind: 'ok'; project: Project }
    | { kind: 'collision'; suggestedName: string; attemptedName: string }
    | { kind: 'error'; message: string }
  > {
    const gitOrigin = gitOriginFromUrl(projectUrl, branch);
    if (!gitOrigin) return { kind: 'error', message: 'Invalid Git repository URL' };
    const action = new ActionInfo('create-project-from-git', 'compute_node', computeNodeId, 'POST');
    action.bodyParameters = {
      git_origin: gitOrigin,
      ...(targetName ? { target_name: targetName } : {}),
      // The workspace whose folder the clone lands in; absent → the default one.
      ...(workspaceId ? { workspace: workspaceId } : {}),
    };
    try {
      const response = await dataManager.callAction<
        { git_origin: GitOrigin; target_name?: string; workspace?: string },
        { project: unknown }
      >(action);
      if (!response?.project) return { kind: 'error', message: 'No project returned' };
      const project = dataManager.updateEntityFromJson<Project>(response.project as Record<string, unknown>);
      return { kind: 'ok', project };
    } catch (err: unknown) {
      const ax = err as {
        response?: { status?: number; data?: { data?: unknown; message?: string } };
        message?: string;
      };
      if (ax.response?.status === 409) {
        const payload = ax.response.data?.data as { suggested_name?: string; attempted_name?: string } | undefined;
        return {
          kind: 'collision',
          suggestedName: payload?.suggested_name ?? '',
          attemptedName: payload?.attempted_name ?? '',
        };
      }
      const message = ax.response?.data?.message ?? ax.message ?? 'Unknown error';
      return { kind: 'error', message };
    }
  }

  /**
   * Move this project into another workspace (`undefined`: the default one). The backend
   * closes everything open in it, moves its folder and re-points this same row. Resolves
   * with whether the new folder was indexed; rejects with the backend's refusal (409 when
   * the destination already has a folder of that name) for the caller to show.
   */
  async switchWorkspace(workspaceId: string | undefined): Promise<{ indexed: boolean }> {
    const res = await this.post<{ project?: Record<string, unknown>; indexed?: boolean }>('switch-workspace', {
      workspace: workspaceId ?? '',
    });
    if (res?.project) dataManager.updateEntityFromJson<Project>(res.project);
    return { indexed: res?.indexed !== false };
  }

  /**
   * Recover a Project that's been deleted but still has dependents (Shells /
   * AgenticProcesses with ``project_id == orphanedId``). The backend picks any
   * dependent's ``workdir``, runs ``Project.recover_by_path`` (same 3-phase
   * primitive ``AgenticProcess.recoverProject`` uses), and rebinds every
   * dependent's ``project_id`` to the recovered id. Returns the recovered
   * Project. Cached via dataManager.
   */
  static async recoverOrphaned(orphanedId: string, computeNodeId: string): Promise<Project | null> {
    const action = new ActionInfo('recover-orphaned-project', 'compute_node', computeNodeId, 'POST');
    action.bodyParameters = { dangling_id: orphanedId };
    const response = await dataManager.callAction<{ dangling_id: string }, { project: unknown; rebound: number }>(
      action,
    );
    if (!response?.project) return null;
    return dataManager.updateEntityFromJson<Project>(response.project as Record<string, unknown>);
  }
}

/**
 * What `POST /project/<id>/deploy` hands back.
 *
 * `deployment` is the placement ROW — the same entity, at the same id, that the
 * local backend has already adopted by the time this resolves. Callers render
 * the persisted Deployment rather than this response: it is a receipt, not the
 * state. Same shape as `AgentDeployResult`, because it is the same verb.
 */
export interface ProjectDeployResult {
  project_id: string;
  deployment?: IDeployment;
  node_typeid?: string;
  host_url?: string;
  reused?: boolean;
  /** A cloud deploy taken on: it runs on, reporting at this activity, until its machine is placed. */
  activity?: Pick<ActivityProgressSpec, 'path' | 'subject_entity'>;
  /** The placement a taken-on deploy lands on, before its machine exists. */
  deployment_id?: string;
}

/** `POST project/<id>/deploy` and `plan_deployment` — every field optional. */
export interface ProjectDeployArgs {
  provider?: 'local' | CloudDeployProvider;
  environment?: string;
  machineSize?: string;
  sourceKind?: DeploymentSourceKind;
  sourceRef?: string | null;
  /** The agent TypeId (`agent-<uuid>`) that answers on the box; `null` = none; omitted = the recommendation. */
  mainAgentId?: string | null;
  /** Who the box signs in as; omitted = the hub's default (the main agent's shared Identity). */
  identity?: DeploymentIdentity;
  tokenAllocation?: AgentTokenAllocation | null;
  deploymentId?: string;
  values?: Record<string, Record<string, string>>;
  /** Values named by where they live, `{credential: {variable: {vault, key}}}`: read from the project's vault at Launch. */
  references?: Record<string, Record<string, { vault: string; key: string }>>;
  /** The hub makes the deployment's read-only cloud key at Launch (a `hub_made` requirement). */
  monitorKey?: boolean;
  /** `private`: every person who talks to the agent gets a machine of their own (the deploy plans a template). */
  agentMode?: AgentMode;
  /** The channels it answers on besides Flowpad messages, which always reach it. */
  channels?: AgentChannel[];
  /** Seconds without activity before a machine pauses. */
  idlePauseSeconds?: number;
  /** The person's own enrolled machine (`flow connect`, approved) to place it on; no machine is created, none deleted. */
  nodeId?: string;
  /** The person confirmed moving `deploymentId` to the machine this deploy names; the old one is cleaned after. */
  confirmMove?: boolean;
  /** `deploymentId` comes to the person's own machine with its public link or invite codes open: what becomes of
   *  them. The hub refuses the deploy (409 `sharing_open`) without it. */
  moveSharing?: MoveSharing;
  /** Commit and push the project's changes first, as a step of the deploy; without it a deploy refuses them. */
  commitChanges?: boolean;
  /** The person saw what the machine still lacks (409 `not_ready`) and publishes without it. */
  acceptMissing?: boolean;
}

export const AGENT_CHANNELS = ['email', 'slack', 'chat_api'] as const;
export type AgentChannel = (typeof AGENT_CHANNELS)[number];

/** `GET project/<id>/deploy_defaults`. */
export interface ProjectDeployDefaults {
  environment: string;
  environments: string[];
  /** The project's recommended main agent (flow.json `main_agent`), as an agent TypeId; null = none. */
  main_agent_id?: string | null;
  /** The project's HEAD commit — a new deployment's default source. */
  source_ref?: string | null;
}

function projectDeployBody(args: ProjectDeployArgs): Record<string, unknown> {
  return {
    ...(args.provider ? { provider: args.provider } : {}),
    ...(args.environment ? { environment: args.environment } : {}),
    // This deploy's box size; never written into a definition (that would dirty the checkout it deploys).
    ...(args.machineSize ? { machine_size: args.machineSize } : {}),
    ...(args.sourceKind ? { source_kind: args.sourceKind } : {}),
    ...(args.sourceRef ? { source_ref: args.sourceRef } : {}),
    // Absent = the project's recommendation; '' = no agent (the backend's spelling of none).
    ...(args.mainAgentId !== undefined ? { main_agent_id: args.mainAgentId ?? '' } : {}),
    ...(args.identity ? { identity: args.identity } : {}),
    ...(args.tokenAllocation !== undefined ? { token_allocation: args.tokenAllocation } : {}),
    ...(args.deploymentId ? { deployment_id: args.deploymentId } : {}),
    ...(args.values && Object.keys(args.values).length ? { values: args.values } : {}),
    ...(args.references && Object.keys(args.references).length ? { references: args.references } : {}),
    ...(args.monitorKey ? { monitor_key: true } : {}),
    ...(args.commitChanges ? { commit_changes: true } : {}),
    ...(args.acceptMissing ? { accept_missing: true } : {}),
    ...(args.agentMode ? { agent_mode: args.agentMode } : {}),
    ...(args.channels ? { channels: args.channels } : {}),
    ...(args.idlePauseSeconds ? { idle_pause_seconds: args.idlePauseSeconds } : {}),
    ...(args.nodeId ? { node_id: args.nodeId } : {}),
    ...(args.confirmMove ? { confirm_move: true } : {}),
    ...(args.moveSharing ? { move_sharing: args.moveSharing } : {}),
  };
}
