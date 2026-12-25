/**
 * The project manifest's read contract — what a project has PUBLISHED, as the
 * backend's `GET project/<id>/published` (and the hub's equivalent) return it.
 * Mirrors the docstring of `flow_sdk/assets/project_manifest.py`; the shape is
 * the backend's, this file only names it.
 */
import type { PublishedPlugin } from '../entities/agent-plugin';

/** The types a manifest row may name (mirrors `PUBLISHABLE_TYPES`). */
export const PUBLISHABLE_TYPES = ['skill', 'subagent', 'markdown', 'mcp', 'agent', 'micro_app'] as const;
export type PublishableType = (typeof PUBLISHABLE_TYPES)[number];

export function isPublishableType(type: string | undefined | null): type is PublishableType {
  return !!type && (PUBLISHABLE_TYPES as readonly string[]).includes(type);
}

/**
 * What a reader can say about one published row.
 * - `in_use`: the carrier is here and indexed (hub: the path exists in the tree)
 * - `install`: on disk, no local row yet (pulled via git, not indexed) — desk only
 * - `stale`: the carrier is newer than the row's `published_at` — desk only
 * - `missing`: named by the manifest, gone from disk
 */
export type PublishedState = 'in_use' | 'install' | 'stale' | 'missing';

/** The fields every manifest-derived row shares — a `PublishedAssetSpec` as JSON. */
export interface PublishedRowBase {
  typeid: string;
  name: string;
  description: string;
  rel_path: string;
  published_at: string;
  /** WHERE the bytes can be fetched (a HubRepoOrigin once uploaded, else a GitOrigin or LocalOrigin document); null for a row published without one. */
  origin?: Record<string, unknown> | null;
}

export interface PublishedRow extends PublishedRowBase {
  body_ref?: BodyRef | null;
  type: string;
  id: string;
  state: PublishedState;
  /** Absolute path when the carrier is on this machine; desk only. */
  posix_path?: string | null;
  /** Whether a local entity row exists; desk only. */
  indexed?: boolean;
  /**
   * What the desk did about putting the document on the hub after the last publish; desk only.
   * `skipped` codes: `type_not_git` | `project_not_linked` | `no_actor`. `failed` carries the
   * publish code, e.g. `asset_conflict` (the hub and this desk both changed the asset),
   * `hub_publish_failed`, `not_git_backed`, `project_not_published`.
   */
  hub_body?: { status: 'published' | 'skipped' | 'failed'; code: string | null } | null;
}

/**
 * Why a row's document cannot be read on the hub.
 * - `type_not_git`: the type is not git-publishable, so the hub never stores its document
 * - `not_on_hub`: nothing registered the asset on the hub (e.g. the project is not linked)
 * - `not_uploaded`: registered, but its document never reached the project's hub repo
 */
export type BodyReason = 'type_not_git' | 'not_on_hub' | 'not_uploaded';

/** The main document of an uploaded asset, as the hub's `fs` action serves it. */
export interface BodyRef {
  type_id: string;
  path: string;
}

/**
 * One row of the hub-wide directory: a published row plus its publisher and
 * hub-body state. The document is readable exactly when `body_ref` is set;
 * otherwise `body_reason` says why not.
 */
export interface DirectoryRow extends PublishedRow {
  source_project_id: string;
  source_project_name: string;
  body_reason: BodyReason | null;
  body_ref: BodyRef | null;
}

/** One published row and its publisher (`GET project/published_asset`), the shape an install is asked in. */
export type PublishedAsset = InstallRequest;

export interface DirectoryFacets {
  types: { type: string; count: number }[];
  projects: { id: string; name: string; count: number }[];
}

/** `GET project/published_directory` — everything the caller's projects published. */
export interface PublishedDirectory {
  rows: DirectoryRow[];
  facets: DirectoryFacets;
  total: number;
}

export const EMPTY_PUBLISHED_DIRECTORY: PublishedDirectory = { rows: [], facets: { types: [], projects: [] }, total: 0 };

export interface UnpublishedRow {
  body_ref?: BodyRef | null;
  typeid: string;
  type: string;
  name: string;
  posix_path: string | null;
  project_id: string | null;
}

export interface PublishedManifestInfo {
  exists: boolean;
  schema: number | null;
  requires: Record<string, string>;
  rel_path: string;
  /** `project_manifest-<uuid>` once the manifest itself is indexed. */
  typeid: string | null;
}

export interface PublishedView {
  manifest: PublishedManifestInfo;
  rows: PublishedRow[];
  /** Assets inside the project that could still be published. `[]` on the hub. */
  unpublished: UnpublishedRow[];
}

/** A project with no manifest (or no project at all), as the read model says it. */
export const EMPTY_PUBLISHED_VIEW: PublishedView = {
  manifest: { exists: false, schema: null, requires: {}, rel_path: '', typeid: null },
  rows: [],
  unpublished: [],
};

/** What the hub relays to a logged-in desktop when a user clicks Install. */
export interface InstallRequest extends PublishedRowBase {
  request_id?: string;
  type: string;
  origin: Record<string, unknown> | null;
  source_project_id: string;
  source_project_name: string;
  /** The release itself, when what is installed is a plugin. */
  plugin?: PublishedPlugin;
}

/** One row of `deps.json` — a published row plus provenance. */
export interface DependencyRow extends PublishedRowBase {
  origin: Record<string, unknown> | null;
  source_project_id: string;
  source_project_name: string;
  installed_at: string;
}

export interface InstallPublishedResult {
  /** Null for a plugin: the project's `flow.json` names it. */
  installed: DependencyRow | null;
  /** The DisplayTarget to open after the install (entity target, or a setup session). */
  show: Record<string, unknown> | null;
  posix_path: string;
  id: string;
}

export interface RequestInstallResult {
  /** How many logged-in desktops received the request; 0 ⇒ show the install snippet. */
  delivered: number;
  request_id: string;
}
