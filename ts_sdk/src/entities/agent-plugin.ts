/**
 * AgentPlugin: a plugin a project makes (`plugin.json`), mirror of `flow_sdk/builtin/agent_plugin.py`.
 * Not `plugin`, which is a Claude Code plugin installed on this computer.
 *
 * What it holds, what stops a release and what was released are read from the project and git each time it is
 * asked; the shapes are `flow_sdk/schema/data_spec/agent_plugin_spec.py`. Reasons, checks and places come as
 * codes with their facts: the UI has the words.
 */
import { APIEntity, dataManager, registerEntity } from '../APIEntity';
import { ActionInfo } from '../models';
import { DockPointerData } from '../models/DockPointer';
import { ViewType } from '../utils/ui/view-types';

export type PluginPartKind = 'skill' | 'mcp' | 'subagent' | 'command' | 'hook';
/** An agent a plugin can be made for; `others` is every agent that loads the shared standard. */
export type PluginTarget = 'claude' | 'codex' | 'copilot' | 'opencode' | 'others';
export type PluginCarry = 'as_is' | 'as_skill' | 'left_out';
export type PluginCarryReason =
  | 'no_commands'
  | 'no_subagents'
  | 'servers_in_settings'
  | 'no_keys'
  | 'directory_refuses_hooks'
  | 'hooks_are_code'
  | 'hook_names_a_tool';
export type PluginPlaceId = 'github' | 'flowpad' | 'claude' | 'codex';
export type PluginPlaceState =
  | 'waiting'
  | 'running'
  | 'live'
  | 'scanning'
  | 'needs_you'
  | 'not_accepted'
  | 'failed'
  | 'skipped';
export type PluginStateName = 'not_released' | 'live' | 'releasing' | 'needs_attention';
export type PluginPartChange = '' | 'new' | 'changed' | 'gone';
export type PluginVersionBump = 'fix' | 'new' | 'gone' | 'first';

/** Which part: enough to name one inside a plugin. */
export interface PluginPartKey {
  kind: PluginPartKind;
  name: string;
}

export interface PluginCell {
  target: PluginTarget;
  carry: PluginCarry;
  reason: PluginCarryReason | null;
}

export interface PluginPart extends PluginPartKey {
  path: string;
  description: string;
  change: PluginPartChange;
  cells: PluginCell[];
  /** A hook: when it runs, and the tool it names. */
  event: string;
  tool: string;
}

export interface PluginSummary {
  id: string;
  name: string;
  description: string;
  /** The version people get now; '' before the first release. */
  version: string;
  state: PluginStateName;
  /** Parts that differ from the last release. */
  changes: number;
  to_fix: number;
  counts: Partial<Record<PluginPartKind, number>>;
  created_at: string | null;
}

export interface PluginPlaces {
  flowpad: boolean;
  claude: boolean;
  codex: boolean;
}

export interface PluginView extends PluginSummary {
  parts: PluginPart[];
  /** What never leaves the project. */
  stays: string[];
  made_for: PluginTarget[];
  places: PluginPlaces;
  /** `owner/repo`, '' without a GitHub remote. */
  repo: string;
  releasing: string;
}

/** Something the project has that a plugin could carry. `fits` is false for what no plugin holds (an agent). */
export interface PluginCandidate {
  kind: string;
  name: string;
  path: string;
  fits: boolean;
}

export interface PluginCheck {
  code: string;
  level: 'blocks' | 'place_refuses' | 'note' | 'passed';
  facts: Record<string, string>;
  place: PluginPlaceId | null;
  fixable: boolean;
}

/** A fix Flowpad made; `undoFix` takes it back. */
export interface PluginFix {
  code: string;
  facts: Record<string, string>;
  path: string;
}

export interface PluginChecks {
  checks: PluginCheck[];
  fixed: PluginFix[];
}

/** A case the plugin did not pass: its skill was not picked, or the answer was not a good one. */
export interface PluginMiss {
  prompt: string;
  skill: string;
  picked: boolean;
  why: string;
}

/** What one agent made of the test cases. No `ran_at`: not run yet. */
export interface PluginTest {
  target: PluginTarget;
  ran_at: string | null;
  cases: number;
  passed: number;
  without: number;
  missed: PluginMiss[];
  error: string;
}

export interface PluginTests {
  cases: number;
  results: PluginTest[];
  running: boolean;
  error: string;
}

export type PluginReleaseStep = 'checked' | 'written' | PluginPlaceId;

export interface PluginReleasePlace {
  id: PluginPlaceId;
  state: PluginPlaceState;
  code: string;
  facts: Record<string, string>;
  /** What the place itself said. */
  detail: string;
  url: string;
}

export interface PluginRelease {
  version: string;
  notes: string;
  author: string;
  released_at: string | null;
  /** On a version made to withdraw another: which, why, and the one whose files it has. */
  withdraws: string;
  why: string;
  same_as: string;
  /** Set once a later version withdrew this one: why. */
  withdrawn: string;
  steps: PluginReleaseStep[];
  left_out: string[];
  places: PluginReleasePlace[];
  error_code: string;
  error: string;
  running: boolean;
}

export interface PluginReleasePlan {
  versions: Partial<Record<PluginVersionBump, string>>;
  suggested: PluginVersionBump;
  notes: string;
  /** Parts the last release has and this one would not. */
  gone: PluginPart[];
  places: PluginPlaceId[];
  repo: string;
}

/** One thing a person gets, as the page they install from says it. */
export interface PublishedPluginPart extends PluginPartKey {
  description: string;
  /** A server: where it is; '' for one that runs on the person's machine. */
  host: string;
  /** A hook: when it runs, the tool it names, and the agents it runs in. */
  event: string;
  tool: string;
  agents: PluginTarget[];
}

/** A release as Flowpad's directory shows it. */
export interface PublishedPlugin {
  typeid: string;
  name: string;
  version: string;
  description: string;
  author: string;
  /** `owner/repo`, and the branch the releases are on. */
  repo: string;
  branch: string;
  released_at: string | null;
  notes: string;
  parts: PublishedPluginPart[];
  /** The variables a person is asked for. */
  asks: string[];
  /** What to type in each agent. */
  commands: Partial<Record<PluginTarget, string[]>>;
}

/** A variable a plugin takes from the person, and the project's credential that holds it. */
export interface PluginAsk {
  name: string;
  credential: string;
  entered: boolean;
}

/** A plugin a project uses: the release that is here, and the one after it. */
export interface PluginPackage {
  typeid: string;
  name: string;
  version: string;
  counts: Partial<Record<PluginPartKind, number>>;
  asks: PluginAsk[];
  /** Its hooks and the servers it runs on this machine: off until the person turns them on here. */
  runs: string[];
  runs_on: boolean;
  newer: string;
  newer_notes: string;
}

export interface PluginSettingsPatch {
  name?: string;
  description?: string;
  made_for?: PluginTarget[];
  places?: PluginPlaces;
}

/** Page segment of a project's plugins (`/dock/project/<projectId>/project-plugins`). */
export const PROJECT_PLUGINS_PAGE = 'project-plugins';
/** Dock option on that page: the plugin it opens. */
export const PROJECT_PLUGIN_PARAM = 'plugin';

@registerEntity
export class AgentPlugin extends APIEntity<AgentPlugin> {
  static type: string = 'agent_plugin';
  static override icon = 'Puzzle';

  description: string = '';
  version: string = '';
  project_id?: string | null;
  asset_ref?: string;

  constructor(entity: Partial<AgentPlugin> = {}) {
    super(entity);
    if (entity) dataManager.deepAssign(this, entity);
  }

  override get dockPointer(): DockPointerData {
    return this.project_id ? AgentPlugin.pagePointer(this.project_id, this.id) : this.defaultDockPointer;
  }

  /** A plugin's page is its project's. */
  static pagePointer(projectId: string, pluginId: string): DockPointerData {
    return new DockPointerData(ViewType.PROJECT, `${projectId}/${PROJECT_PLUGINS_PAGE}`, {
      [PROJECT_PLUGIN_PARAM]: pluginId,
    });
  }

  /** The plugins a project makes, its own first. */
  static async listForProject(projectId: string): Promise<PluginSummary[]> {
    const info = new ActionInfo('plugins', 'project', projectId, 'GET');
    return (await dataManager.callAction<void, { plugins: PluginSummary[] }>(info))?.plugins ?? [];
  }

  /** What the project has that a plugin could carry. */
  static async candidates(projectId: string): Promise<PluginCandidate[]> {
    const info = new ActionInfo('plugin-parts', 'project', projectId, 'GET');
    return (await dataManager.callAction<void, { parts: PluginCandidate[] }>(info))?.parts ?? [];
  }

  /** A new plugin of these parts; answers its id. */
  static async createInProject(projectId: string, name: string, parts: PluginPartKey[]): Promise<string> {
    const info = new ActionInfo('create-plugin', 'project', projectId, 'POST');
    info.bodyParameters = { name, parts };
    return (await dataManager.callAction<unknown, { id: string }>(info)).id;
  }

  // Everything below addresses a plugin by its id: the page has the id before (and without) the row.

  private static ask<T>(id: string, action: string): Promise<T> {
    return dataManager.callAction<void, T>(new ActionInfo(action, AgentPlugin.type, id, 'GET'));
  }

  private static tell<T>(id: string, action: string, body: Record<string, unknown> = {}): Promise<T> {
    const info = new ActionInfo(action, AgentPlugin.type, id, 'POST');
    info.bodyParameters = body;
    return dataManager.callAction<unknown, T>(info);
  }

  static view = (id: string) => AgentPlugin.ask<PluginView>(id, 'view');
  static checks = (id: string) => AgentPlugin.ask<PluginChecks>(id, 'checks');
  static tests = (id: string) => AgentPlugin.ask<PluginTests>(id, 'tests');
  /** Runs on the person's own plan, so only when they ask. */
  static runTests = (id: string) => AgentPlugin.tell<PluginTests>(id, 'run-tests', {});
  static releasePlan = (id: string) => AgentPlugin.ask<PluginReleasePlan>(id, 'release-plan');
  static releases = async (id: string) =>
    (await AgentPlugin.ask<{ releases: PluginRelease[] }>(id, 'releases')).releases;
  /** How many people have it in a project; null when nobody can say (signed out, not published). */
  static peopleUsing = async (id: string) => (await AgentPlugin.ask<{ people: number | null }>(id, 'use')).people;

  static setParts = (id: string, parts: PluginPartKey[]) => AgentPlugin.tell<PluginView>(id, 'parts', { parts });
  static setSettings = (id: string, settings: PluginSettingsPatch) =>
    AgentPlugin.tell<PluginView>(id, 'settings', { settings });
  /** Bring back a part the last release has. */
  static keep = (id: string, part: PluginPartKey) =>
    AgentPlugin.tell<PluginView>(id, 'keep', { kind: part.kind, name: part.name });

  /** Everything Flowpad can put right by itself. */
  static fix = (id: string) => AgentPlugin.tell<PluginChecks>(id, 'fix');
  static undoFix = (id: string, fix: PluginFix) =>
    AgentPlugin.tell<PluginChecks>(id, 'undo', { code: fix.code, path: fix.path });

  /** Send it out to these places. Answers once it started; the page follows it. */
  static release = (id: string, version: string, notes: string, places: PluginPlaceId[]) =>
    AgentPlugin.tell<PluginRelease>(id, 'release', { version, notes, places });
  /** Go on where a release stopped, or ask one place again. */
  static retry = (id: string, version: string, place?: PluginPlaceId) =>
    AgentPlugin.tell<PluginRelease>(id, 'retry', { version, place: place ?? '' });
  static withdraw = (id: string, version: string, why: string) =>
    AgentPlugin.tell<PluginRelease>(id, 'withdraw', { version, why });
  /** What a directory said about a version: no directory can be asked, so the person says it. */
  static mark = (id: string, version: string, place: PluginPlaceId, live: boolean, reason = '') =>
    AgentPlugin.tell<PluginRelease>(id, 'mark', { version, place, live, reason });
  /** The file to upload to the Codex directory. */
  static package = (id: string, version: string) =>
    AgentPlugin.tell<{ path: string; name: string }>(id, 'package', { version });
}
