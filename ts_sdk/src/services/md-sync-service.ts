/**
 * Markdown sync — what `syncmd` says about a project's harness markdown files
 * (flow_sdk/app/actions/md_sync_action.py). `syncmd` is an optional command-line tool: a
 * missing or old one is a `state` of the answer, never a failed call.
 */
import { dataManager } from '../APIEntity';
import { ActionInfo } from '../models/ActionInfo';
import { isHubOnly } from '../utils/hub-runtime';

/** `MdSyncState` in flow_sdk/schema/data_spec/md_sync_spec.py. */
export enum MdSyncState {
  OK = 'ok',
  UNAVAILABLE = 'unavailable',
  OUTDATED = 'outdated',
  NOT_A_REPO = 'not_a_repo',
  ERROR = 'error',
}

/** Why a source is listed as not synced: syncmd's `UnconfiguredKind`. */
export enum MdSyncUnsyncedKind {
  /** It has files syncmd can sync, or delete. */
  UNSYNCED_COPY = 'unsynced_copy',
  /** Only the tool's own folder, with nothing syncmd knows in it. */
  NO_TARGET = 'no_target',
}

/** One group of equivalent files a sync would bring together. */
export interface MdSyncStale {
  name: string;
  kind: string;
  /** The file the others are brought to. */
  source: string;
  /** The files a sync writes. */
  targets: string[];
  /** The first changed lines: `-` the first target's, `+` the source's. */
  preview: string[];
}

/** A source with files in the repo that is not synced. */
export interface MdSyncUnsynced {
  source: string;
  kind: MdSyncUnsyncedKind;
  paths: string[];
}

export interface MdSyncStatus {
  state: MdSyncState;
  version: string;
  stale: MdSyncStale[];
  unsynced: MdSyncUnsynced[];
  /** The sources the repository syncs now (`claude`, `agents`, …). */
  active: string[];
  /** On the answer to a sync: how many files it wrote. */
  written?: number | null;
  /** `unavailable` / `outdated`: the command that installs or updates syncmd. */
  install_hint: string;
  detail: string;
}

/** One git repository of the list: the open project's, or a package's it uses. */
export interface MdSyncProject {
  name: string;
  /** The repository's folder: what a sync names. */
  root: string;
  /** A package of the open project, not the project itself. */
  package: boolean;
  status: MdSyncStatus;
}

export class MdSyncService {
  constructor(private readonly node: { type: string; id: string }) {}

  private async call<T>(subpath: string, projectId: string, body?: Record<string, unknown>): Promise<T | null> {
    // The hub has no project folder of this machine to look at.
    if (isHubOnly()) return null;
    const action = new ActionInfo('md_sync', this.node.type, this.node.id, body ? 'POST' : 'GET');
    action.subpath = subpath;
    if (body) action.bodyParameters = { project_id: projectId, ...body };
    else action.queryParameters = { project_id: projectId };
    return (await dataManager.callAction<unknown, T>(action)) ?? null;
  }

  /** What a sync would do in the project (always first) and in each package it uses. Writes nothing. */
  async status(projectId: string): Promise<MdSyncProject[] | null> {
    return (await this.call<{ projects: MdSyncProject[] }>('status', projectId))?.projects ?? null;
  }

  /**
   * Bring the stale files of the repository at `root` together — only group `group`'s when one is named;
   * answers its status as it is now, with `written`.
   */
  sync(projectId: string, root: string, group?: string): Promise<MdSyncStatus | null> {
    return this.call('sync', projectId, group ? { root, group } : { root });
  }

  /** Start syncing source `name` in the repository at `root` (saved in its syncmd.toml). */
  addSource(projectId: string, root: string, name: string): Promise<MdSyncStatus | null> {
    return this.call('source/add', projectId, { root, name });
  }

  /** Delete the files of source `name` from the repository at `root`. */
  deleteSource(projectId: string, root: string, name: string): Promise<MdSyncStatus | null> {
    return this.call('source/delete', projectId, { root, name });
  }
}

/** Ready-to-use singleton wired to the local compute node. */
export const mdSyncService = new MdSyncService({ type: 'compute_node', id: '@local' });
