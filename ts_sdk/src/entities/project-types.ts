/**
 * The wire shape of a project row, separate from the Project class that hydrates it.
 * See the layering rule in `entities/compute-node/compute-node-types.ts`.
 */
import type { IEntity } from '../IEntity';
import type { IStakeholders } from '../models/ChatRoom';
import type { GitOrigin } from '../models/GitOrigin';
import type { PluginPackage } from './agent-plugin';
import type { ConversationParticipant } from './conversation';

export interface ProjectMember {
  member_id: string;
  name: string;
  joined_at: string | null;
  last_seen_at: string | null;
}

/** Mirror of the backend computed `Project.context_dir_infos` entries — one per
 *  RESOLVED dependency (a dependency with a local folder). */
export interface ProjectContextDirInfo {
  path: string;
  /** Origin kind stamped at link time — "git" for cloned repos, else "local". */
  origin_kind: string;
  /** The linked Folder entity's typeid (e.g. "folder-<uuid>") — referenced by
   *  UI surfaces like the push-notify message chip. Empty for legacy dirs. */
  typeid?: string;
  /** The `flow.json` dependency name this folder resolves; empty for a legacy link. */
  dependency?: string;
  /** False for an `optionalDependencies` entry. */
  required?: boolean;
  /** A local package: used on this device only, recorded in no project file. */
  local?: boolean;
  /** The dependency that declared this one, for a transitive dependency; else empty. */
  via?: string;
}

/** Backend-owned project lifecycle; resolving files does not imply runtime readiness. */
/** Where one node of the setup tree stands (`setup.node`). */
export type SetupNodeState =
  | 'pending'
  | 'running'
  | 'done'
  | 'failed'
  | 'blocked'
  | 'refused'
  | 'held'
  | 'skipped'
  | 'stopped';

/** One step of a node's wizard, as its run answered it. */
export interface SetupStepAnswer {
  exit_code?: number;
  detail?: string;
  ran?: boolean;
}

/** A node's `prepare` / `run` wizard result: its own verdict and each step's answer. */
export interface SetupWizardAnswer extends SetupStepAnswer {
  steps?: Record<string, SetupStepAnswer>;
}

/** One asset of the setup tree (`SetupNodeResult`): set up after its children. */
export interface SetupNodeResult {
  id: string;
  label: string;
  /** Depth under the root (root = 0). */
  level: number;
  state: SetupNodeState;
  detail: string;
  prepare: SetupWizardAnswer | null;
  run: SetupWizardAnswer | null;
  children: SetupNodeResult[];
  /** Set up already under another parent this run; its subtree shows there. */
  shared: boolean;
}

/** The whole setup (`SetupTreeResult`): the root node, and the run's own verdict. */
export interface SetupTreeResult {
  state: SetupNodeState;
  detail: string;
  root: SetupNodeResult | null;
  total: number;
  done: number;
  ran: boolean;
  /** When the run ended (ISO, UTC) — the setup page's "Last run". */
  finished_at?: string | null;
}

export interface ProjectLoadResult {
  state: 'ready' | 'setup_required' | 'running' | 'failed';
  detail: string;
  run: string | null;
  project_id: string;
  asset: string | null;
  /** Consumer session whose saved display was checked, not just provider readiness. */
  display?: string | null;
  /** A failed load setup has not been tried for yet: an approved Load runs setup, then loads again. */
  setup_available?: boolean;
  /** What the check found, for a `setup_required` load: the tree as it stands before anything runs. */
  tree?: SetupTreeResult | null;
  /** What a `running` load is doing: `load` only starts what is set up, `setup` sets up first. */
  phase?: 'load' | 'setup' | null;
  /** A `ready` app that opened because it answers, checked behind it: what its setup still owes (a
   *  credential that expired under it), `''` for nothing, `null`/absent while that check has not answered. */
  setup_owed?: string | null;
  /** A `failed` load whose setup was held, and by what: `first_run_setup` until first-run setup ends all green. */
  blocked?: 'first_run_setup' | null;
}

/** Where a declared dependency stands on THIS machine. */
export type DependencyStateName = 'ready' | 'missing' | 'unreachable' | 'not_installed' | 'invalid' | 'not_found';

/** Mirror of the backend `DependencyState` — one `flow.json` dependency as it
 *  stands here. What every dependency action answers. */
export interface DependencyState {
  project_id?: string | null;
  home_page?: string | null;
  lifecycle?: ProjectLoadResult | null;
  name: string;
  /** As declared: an id (`<type>-<uuid>` / `<kind>.id.<uuid>`), or — in a project's own
   *  file — `git+<url>#<branch>`, `hub:<project-id>`, `file:<path>`. */
  source: string;
  /** False for an `optionalDependencies` entry — fetched only on install. */
  required: boolean;
  /** A local package: used on this device only, recorded in no project file. */
  local?: boolean;
  /** The sub-folder of the source the dependency points at; "." for its root. */
  path: string;
  state: DependencyStateName;
  /** The resolved local folder (`ready` only). */
  local_path?: string | null;
  /** Why it is not ready, or a note on a ready one (a branch mismatch). */
  reason?: string | null;
  /** The dependency that declared it, for one reached transitively; null = this project. */
  via?: string | null;
  /** Every hop from the project to this one: the dependencies on the way, or the project's own
   *  asset (`data_source/<name>`) that declared it. Empty for the project's own file. */
  via_path?: string[];
  /** The TypeId an id entry resolved to. */
  typeid?: string | null;
  /** The entry's human-friendly name and description. */
  label?: string | null;
  description?: string | null;
  /** A required, not-ready dependency whose warning was dismissed until the next restart. */
  dismissed: boolean;
  /** A git checkout Flowpad cloned, or a Local package's folder: commits behind its remote, as of the last fetch. */
  behind?: number;
  /** Why the last "pull to latest" left this checkout where it was. */
  pull_error?: string | null;
  /** What it is, when it is the release of a plugin. */
  plugin?: PluginPackage | null;
}

/** A project's visual identity, from the `brand` block of
 *  `.flow/customization/string.json`. Every field is optional; the block itself
 *  is null unless at least one survived validation.
 *
 *  `logo` / `logo_dark` are REPO-RELATIVE paths the backend has already
 *  confirmed exist and are inside the project root — hand them straight to
 *  `useFS(projectTypeId).getDownloadUrl(path)`, no probe needed. */
export interface ProjectBrand {
  name?: string | null;
  tagline?: string | null;
  /** CSS colour for the accent. Apply it SCOPED to the branded container, never
   *  to `documentElement` — see `useHelpdeskBrand`. */
  accent?: string | null;
  logo?: string | null;
  logo_dark?: string | null;
}

/** Optional per-project branding read from `.flow/customization/`.
 *  Mirrors the backend `Project.customization` computed field. Image bytes are
 *  fetched on demand via the `fs` download action; here only a flag (home
 *  background) or a relative path (brand logos). */
export interface ProjectCustomization {
  /** From `.flow/customization/string.json` — overrides the home greeting. */
  home_title?: string | null;
  /** True when `.flow/customization/home.png` exists → render it as background. */
  has_home_background?: boolean;
  /** Null when the project ships no usable brand block. */
  brand?: ProjectBrand | null;
}

export interface IProject extends IEntity {
  /** Hub role roster — the generic `members` cache from the Entity base. */
  members?: ConversationParticipant[];
  /** Portable repository identity; the hub sends it under its wire name `git_origin`. */
  origin?: GitOrigin | null;
  git_origin?: GitOrigin | null;
  hub_published_at?: string | null;
  version_conflicts?: string[];
  last_mode?: string | null;
  locale?: string | null;
  icon_color?: string | null;
  session_code?: string | null;
  host_member_id?: string | null;
  presence?: ProjectMember[];
  /** The rooms and people attached to the project without being its members (this machine only). */
  stakeholders?: IStakeholders;
  include_dirs?: string[];
  context_roots?: string[];
  context_dir_infos?: ProjectContextDirInfo[];
  customization?: ProjectCustomization;
  hidden?: boolean;
  scratch?: boolean;
  folder_name_mismatch?: string | null;
}
