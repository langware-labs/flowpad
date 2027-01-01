/**
 * A button that starts a worker on something goes through `components/workers` (`ContextWorkerButton`,
 * `useStartWorker`, `startContextWorker`): one rule finds the project, asks when there is none, and comes back to the
 * session the item already has. Twenty-eight buttons once each did that their own way, and one ran a message in an
 * empty folder without saying so.
 *
 * Starting a session any other way is for the cases below, where there is no item to work on.
 */
import { readdirSync, readFileSync } from 'node:fs';
import { join, relative, resolve } from 'node:path';
import { expect, it } from 'vitest';

const SRC = resolve(__dirname, '../../src');

const ALLOWED: Record<string, string[]> = {
  'a new chat, which is about nothing yet': [
    'components/chats-navigator/ChatsNavigator.tsx',
    'components/data-sources/DataSourcesView.tsx',
    'components/project-plugins/try-plugin.ts',
    'components/quick-create/QuickCreatePanel.tsx',
    'components/terminal/interactive-terminal/ProcessToolbar.tsx',
    'components/top-nav-bar/NewChatButton.tsx',
    'navigation/NavigationActions.ts',
    'navigation/open-new-chat.ts',
    'navigation/record-type-nav.ts',
    'navigation/ui-actions.ts',
    'pages/flow-page/use-new-build.ts',
    'pages/flow-page/use-start-vibe-session.ts',
    'pages/flow-page/vibe-chat-pane.tsx',
    'pages/flow-page/vibe-new-chat.tsx',
    'pages/flow-page/vibe-no-process-workspace.tsx',
    'pages/flow-page/vibe-workspace.tsx',
    'pages/home-landing/HomeLanding.tsx',
    'tabs/useTerminalStripController.tsx',
  ],
  'a chat with an agent, in the project it is opened in': [
    'components/agents/use-agent-launcher.ts',
    'components/assets/editor/subagent/SubAgentAssetEditor.tsx',
  ],
  'the chat panel beside a page, started by its first message': [
    'components/entity-execution-panel/EntityExecutionPanel.tsx',
  ],
  'a wizard, which names its own folder': ['components/wizard/start-wizard-process.ts'],
  'work on a folder': [
    'components/lens-viewer/LlmIndexersViewer.tsx',
    'components/terminal/interactive-terminal/use-worktree-actions.ts',
    'notifications/commands.ts',
  ],
  'work on this computer, outside any project': ['components/errors/use-warning-action.ts'],
};

const STARTS = [
  /\.createProcess\(/,
  /\bAgenticProcess\.(openTab|spawn|runInBackground|newHeadless)\(/,
  /\bagent\.use\(/,
  /\b(openNewChat|openNewChatOrExplain|createVibeProcessForProject|continueVibeSessionForProject|launchVibeSessionForProject|useStartVibeSession)\(/,
];

function* sources(dir: string): Generator<string> {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = join(dir, entry.name);
    if (entry.isDirectory()) yield* sources(path);
    else if (/\.tsx?$/.test(entry.name)) yield path;
  }
}

it('only the listed places start a session without the context worker button', () => {
  const found = [...sources(SRC)].filter((file) => {
    const code = readFileSync(file, 'utf8').replace(/^\s*(\/\/|\/?\*).*$/gm, '');
    return STARTS.some((start) => start.test(code));
  });
  expect(found.map((file) => relative(SRC, file)).sort()).toEqual(Object.values(ALLOWED).flat().sort());
});
