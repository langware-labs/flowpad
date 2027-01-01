/**
 * Runs a link action — the one place an action id (`link-actions.ts`) becomes a call.
 * Navigation goes through `NavigationActions`; preview and copy are the two actions
 * that stay on the page.
 */
import { browserProfileManager, type ProfileChoice } from '@src/lib/browser-profiles';
import { dataContext, fsStore, openTerminalFromComputeNode, Shell, type AgenticProcess, type FileChoice } from '@sdk';
import { t } from '@lingui/core/macro';
import { errorMessage } from '@src/lib/error-message';
import { commandOf, isWebUrl, lightboxMediaName, positionOf } from '@src/lib/link-kind';
import { LOCAL_COMPUTE_NODE } from '@src/navigation/asset-doc-types';
import type { NavigationActions } from '@src/navigation/NavigationActions';
import { SeveralFiles } from '@src/navigation/NavigationError';
import { notify } from '@src/notifications/notify';
import type { CommandMode, LinkActionId } from './link-actions';
import { resolveLink, type LinkSource } from './link-events';

export interface LinkMedia {
  url: string;
  name: string;
}

/** The browser profile a command's pages open in; null is the system default. */
export type CommandBrowser = ProfileChoice | null;

export type LinkAction =
  | { id: Exclude<LinkActionId, 'browser-profile' | 'command-browser'> }
  | ({ id: 'browser-profile' } & ProfileChoice);

export interface LinkHandlerDeps {
  navigation: NavigationActions;
  source: LinkSource | null;
  host: AgenticProcess | null;
  preview: (media: LinkMedia) => void;
  /** Which of the files a clicked name fits; null when the person picks none. */
  pickFile: (files: FileChoice[]) => Promise<FileChoice | null> | undefined;
  /** The browser profile command links open pages in. */
  commandBrowser?: CommandBrowser;
}

/** A plain terminal (no agent behind it) that a command can be typed into. */
export function plainShell(source: LinkSource | null): Shell | null {
  return source instanceof Shell && !source.agentic_process_id ? source : null;
}

/** Run a command link's command where `mode` says. */
async function runCommand(mode: CommandMode, link: string, deps: LinkHandlerDeps): Promise<void> {
  const { source, host, navigation } = deps;
  const browser = deps.commandBrowser ?? null;
  const command = commandOf(link);
  const cwd = host?.workdir ?? (source as { workdir?: string | null } | null)?.workdir ?? undefined;
  if (mode === 'run-here') {
    const shell = plainShell(source);
    if (shell) {
      await shell.sendInput(`${await browserProfileManager.command(command, browser, 'terminal')}\r`);
      return;
    }
    if (host?.supports_shell_command) {
      await host.runShellCommand(await browserProfileManager.command(command, browser, 'session'));
      return;
    }
    mode = 'run-flowpad';
  }
  if (mode === 'run-flowpad') {
    await navigation.openNewShell({ startCommand: await browserProfileManager.command(command, browser, 'terminal'), cwd });
    return;
  }
  const nodeId = dataContext.computeNode?.id;
  if (!nodeId) throw new Error(t`No machine to open a terminal on`);
  await openTerminalFromComputeNode(nodeId, command, cwd, browser);
}

/**
 * The bytes behind an image/video link: a web URL as itself, a file reference as the
 * source's own machine serves it (the path the backend resolved, on its compute node).
 * A source on no node — a headless chat, a message — resolved its path on this machine,
 * which is where the backend looked (`Entity.link_node`).
 */
async function mediaFor(link: string, source: LinkSource | null): Promise<LinkMedia | null> {
  const name = lightboxMediaName(link);
  if (!name) return null;
  if (isWebUrl(link)) return { url: link, name };
  if (!source) return null;
  const node = source.computeNodeTypeId ?? LOCAL_COMPUTE_NODE;
  const path = (await resolveLink(link, source))?.path;
  return path ? { url: fsStore.getState().getDownloadUrl(node, path), name } : null;
}

function copyLink(link: string): void {
  navigator.clipboard.writeText(link).then(
    () => notify.success({ title: t`Link copied` }),
    (error: unknown) =>
      notify.error({
        title: t`Could not copy link`,
        message: errorMessage(error, t`Clipboard unavailable`),
        forceToast: true,
      }),
  );
}

/** Run `action`. A file name several files have is asked about, then the action runs on the picked one. */
export async function runLinkAction(action: LinkAction, link: string, deps: LinkHandlerDeps): Promise<void> {
  try {
    await runOn(action, link, deps);
  } catch (error) {
    if (!(error instanceof SeveralFiles)) throw error;
    const picked = await deps.pickFile(error.files);
    if (picked) await runOn(action, picked.path + positionOf(link), deps);
  }
}

async function runOn(action: LinkAction, link: string, deps: LinkHandlerDeps): Promise<void> {
  const { navigation, source, host } = deps;
  // From inside a session's chat or terminal the tab is that session's to place (`openLink`).
  const openAsTab = () => (host ? navigation.openLink(link, source, host.id) : navigation.openLink(link, source));
  switch (action.id) {
    case 'run-here':
    case 'run-flowpad':
    case 'run-external':
      return runCommand(action.id, link, deps).catch((error: unknown) => {
        notify.error({ title: t`Could not run the command`, message: errorMessage(error, String(error)), forceToast: true });
      });
    case 'preview': {
      // Media previews in place; anything the preview can't resolve opens as a tab, which
      // also reports the failure the way every other link does.
      const media = await mediaFor(link, source).catch((error: unknown) => {
        if (error instanceof SeveralFiles) throw error;
        return null;
      });
      if (media) deps.preview(media);
      else await openAsTab();
      return;
    }
    case 'show-in-display':
      if (host) await navigation.showLinkInDisplay(link, host);
      return;
    case 'open':
      return openAsTab();
    case 'vibe':
      if (host) await navigation.enterVibe({ link, source, host });
      return;
    case 'browser':
      return navigation.openLinkInBrowser(link, source);
    case 'browser-profile':
      return navigation.openLinkInBrowserProfile(link, source, action.browser, action.profile);
    case 'copy':
      return copyLink(commandOf(link));
  }
}
