import { t } from '@lingui/core/macro';
import type { AgenticProcess, PluginTarget } from '@sdk';

import { ViewMode } from '@src/contexts/view-mode-context';
import { openNewChatOrExplain, type OpenNewChatOptions } from '@src/navigation/open-new-chat';
import type { NavigationActions } from '@src/navigation/NavigationActions';

/** An agent a session of ours can run; `others` is every agent that is not. */
export type TryAgent = Exclude<PluginTarget, 'others'>;

/** What a session that tries a plugin carries, under `context_data.plugin` (`flow_sdk/plugins/session.py`). */
export interface TriedPlugin {
  id: string;
  name: string;
  /** How many of its changes are not released. */
  changes: number;
  agents: TryAgent[];
}

const WORKERS: Record<TryAgent, NonNullable<OpenNewChatOptions['workerType']>> = {
  claude: 'claude_code',
  codex: 'codex',
  copilot: 'copilot',
  opencode: 'opencode',
};

export const agentOf = (worker: string | null | undefined): TryAgent | undefined =>
  (Object.keys(WORKERS) as TryAgent[]).find((agent) => WORKERS[agent] === worker);

export const agentsToTry = (madeFor: PluginTarget[]): TryAgent[] =>
  madeFor.filter((x): x is TryAgent => x !== 'others');

export function triedIn(process: AgenticProcess): TriedPlugin | null {
  const tried = process.context_data?.plugin as TriedPlugin | undefined;
  return tried?.id && tried.name ? tried : null;
}

/** A session with the plugin as its files are now, in a folder of its own: nothing is installed. */
export const tryPlugin = (
  navigation: NavigationActions,
  projectId: string,
  plugin: TriedPlugin,
  agent: TryAgent,
) =>
  openNewChatOrExplain(navigation, {
    projectId,
    cwd: null,
    workerType: WORKERS[agent],
    // The chat: it says which of the plugin's skills and tools the agent took.
    mode: ViewMode.Standard,
    title: t`Trying ${plugin.name}`,
    contextData: { plugin },
  });
