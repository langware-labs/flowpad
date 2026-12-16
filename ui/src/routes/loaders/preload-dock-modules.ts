/**
 * Non-blocking route-module preloader invoked from `loadAgentApp` before
 * `initSdk` / tab materialization finishes.
 *
 * Dock views and asset editors are `React.lazy()`-split so cold `/dock/shell`
 * loads stay small. Without preloading, those lazy chunks only start fetching
 * AFTER the loader finishes — directly into the shell's mount-time API burst
 * over 6 HTTP/1.1 sockets, turning each lazy boundary into a multi-second
 * serial stall. Firing the exact active URL's imports during the loader
 * overlaps module fetch with `initSdk` / `setupTabAndAdopt` while sockets are
 * otherwise idle, without adding any unused chunks to other routes.
 */

import { preloadEditorModule } from '@src/components/assets/editor/editor-modules';

const swallow = () => undefined;

const LAYOUT_VIEW_RE = /^\/(?:dock|dev|win)\/([^/]+)/;

export function preloadDockModules(requestUrl: URL): void {
  if (typeof window === 'undefined') return;
  const { pathname, searchParams } = requestUrl;
  const topView = LAYOUT_VIEW_RE.exec(pathname)?.[1];
  const viewMode = searchParams.get('viewMode');
  const hasDisplay = pathname.includes('/display/');
  const isVibe = topView === 'vibe' || viewMode === 'vibe' || hasDisplay;
  const isShell = topView === 'shell' || topView === 'vibe';
  const isProjectOrAssets = topView === 'assets' || topView === 'project';

  if (isShell) {
    if (isVibe) {
      // Vibe sessions default to the chat surface (`VibeChatPane` inside
      // `WorkspaceSessionPane`); preloading `TerminalPanel`/`SimpleChatPane`
      // here would flood the HTTP/1.1 connection pool with ~60 unused terminal
      // modules while `loadAgentApp`'s API calls are in flight.
      void import('@src/pages/flow-page/vibe-workspace').catch(swallow);
      void import('@src/pages/flow-page/asset-vibe-workspace').catch(swallow);
      void import('@src/pages/flow-page/vibe-chat-pane').catch(swallow);
      void import('@src/pages/flow-page/workspace-session-pane').catch(swallow);
    } else {
      void import('@src/components/terminal/TabbedTerminal').catch(swallow);
      void import('@src/components/terminal/TerminalPanel').catch(swallow);
      void import('@src/components/terminal/interactive-terminal/SimpleChatPane').catch(swallow);
    }
    return;
  }

  if (isProjectOrAssets) {
    void import('@src/pages/flow-page/asset-vibe-workspace').catch(swallow);
    if (isVibe) {
      void import('@src/pages/flow-page/vibe-chat-pane').catch(swallow);
      void import('@src/pages/flow-page/workspace-session-pane').catch(swallow);
    }
    if (pathname.includes('/display/web-app')) {
      void import('@src/components/webapp-viewer').catch(swallow);
      return;
    }
    void import('@src/components/assets/AssetsPage').catch(swallow);
    const editorMatch = pathname.match(/\/editor\/([^/]+)/);
    if (editorMatch?.[1]) {
      // Preload the editor router + active editor chunk on the critical path;
      // deferring AssetsNavigatorSwitch keeps ~50 sidebar modules and their
      // mount-time inventory queries from starving loadAgentApp and the editor.
      void import('@src/components/assets/editor/AssetEditorRouter').catch(swallow);
      preloadEditorModule(editorMatch[1]);
      if (editorMatch[1] === 'agent') {
        void import('@src/components/assets/AssetsNavigatorSwitch').catch(swallow);
        void import('@src/components/agent-resources/AgentResourcesNavigator').catch(swallow);
      }
    } else if (!hasDisplay) {
      void import('@src/components/assets/AssetsNavigatorSwitch').catch(swallow);
      void import('@src/components/assets/AssetsNavigator').catch(swallow);
      void import('@src/components/assets/AssetsBrowsePage').catch(swallow);
      if (pathname.includes('/project-deployments') || /\/project\/[^/]+\/?$/.test(pathname)) {
        void import('@src/components/project-home/ProjectHome').catch(swallow);
      }
    }
    return;
  }

  if (topView === 'tag') {
    void import('@src/components/graph-view/TagGraphView').catch(swallow);
    return;
  }

  if (topView === 'web-app') {
    void import('@src/components/webapp-viewer').catch(swallow);
    if (isVibe) {
      void import('@src/pages/flow-page/vibe-workspace').catch(swallow);
      void import('@src/pages/flow-page/vibe-chat-pane').catch(swallow);
      void import('@src/pages/flow-page/workspace-session-pane').catch(swallow);
    }
    return;
  }

  if (topView === 'stream_inbox') {
    void import('@src/components/stream-inbox-view/StreamInboxView').catch(swallow);
    return;
  }

  if (topView === 'agent') {
    void import('@src/components/stream-inbox-view/AgentStreamInboxView').catch(swallow);
    void import('@src/components/stream-inbox-view/StreamInboxView').catch(swallow);
    return;
  }

  if (topView === 'data-sources') {
    void import('@src/components/data-sources/DataSourcesView').catch(swallow);
    const tail = pathname.replace(/^\/(?:dock|dev|win)\/data-sources\/?/, '');
    const [head, tab, conversation] = tail.split('/').filter(Boolean);
    if (head === 'drivers') {
      void import('@src/components/data-sources/DataDriversView').catch(swallow);
    } else if (head === 'channels') {
      void import('@src/components/data-sources/MessageChannelsList').catch(swallow);
    } else if (head) {
      void import('@src/components/data-sources/DataSourcePage').catch(swallow);
      if (tab === 'messages') {
        if (conversation) {
          void import('@src/components/conversation/ConversationPanel').catch(swallow);
        } else {
          void import('@src/components/stream-inbox-view/StreamInboxView').catch(swallow);
        }
      } else if (tab === 'events') {
        void import('@src/components/automations/BusStream').catch(swallow);
      } else if (tab === 'files') {
        void import('@src/components/data-sources/SourceFiles').catch(swallow);
      }
    }
  }
}
