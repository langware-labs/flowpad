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

const swallow = () => undefined;

function preloadAssetEditor(editor: string): void {
  switch (editor) {
    case 'skill':
      void import('@src/components/assets/editor/skill/SkillAssetEditor').catch(swallow);
      break;
    case 'subagent':
      void import('@src/components/assets/editor/subagent/SubAgentAssetEditor').catch(swallow);
      break;
    case 'markdown':
    case 'claude_md':
    case 'plan':
    case 'claude_memory':
    case 'claude_rules':
    case 'note':
      void import('@src/components/assets/editor/markdown/PlainMarkdownAssetEditor').catch(swallow);
      break;
    case 'html':
      void import('@src/components/html-preview/HtmlPreview').catch(swallow);
      break;
    case 'mcp_app':
      void import('@src/components/mcp-app-preview/McpAppPreview').catch(swallow);
      break;
    case 'image':
    case 'video':
    case 'audio':
      void import('@src/components/media-viewer/MediaViewer').catch(swallow);
      break;
    case 'code':
      void import('@src/components/code-editor/CodeEditor').catch(swallow);
      break;
    case 'pdf':
      void import('@src/components/pdf-viewer/PdfViewer').catch(swallow);
      break;
    case 'docx':
      void import('@src/components/docx-viewer/DocxViewer').catch(swallow);
      break;
    case 'ics':
      void import('@src/components/ics-viewer/IcsViewer').catch(swallow);
      break;
    case 'archive':
      void import('@src/components/archive-preview/ArchivePreview').catch(swallow);
      break;
    case 'value':
      void import('@src/components/value-viewer/ValueViewer').catch(swallow);
      break;
    case 'task':
      void import('@src/components/assets/editor/task/TaskAssetEditor').catch(swallow);
      break;
    case 'agent':
      void import('@src/components/assets/editor/agent-profile/AgentProfileEditor').catch(swallow);
      void import('@src/components/assets/AssetsNavigatorSwitch').catch(swallow);
      void import('@src/components/agent-resources/AgentResourcesNavigator').catch(swallow);
      break;
    case 'app':
      void import('@src/components/assets/editor/app-profile/AppEditor').catch(swallow);
      break;
    case 'spreadsheet':
      void import('@src/components/assets/editor/spreadsheet/SpreadsheetAssetEditor').catch(swallow);
      break;
    case 'chart':
      void import('@src/components/assets/editor/chart/ChartAssetEditor').catch(swallow);
      void import('@src/components/assets/editor/chart/ExcalidrawChartView').catch(swallow);
      void import('@excalidraw/excalidraw').catch(swallow);
      break;
    case 'deck':
      void import('@src/components/assets/editor/deck/DeckViewer').catch(swallow);
      break;
    case 'deck_template':
      void import('@src/components/assets/editor/deck-template/DeckTemplateViewer').catch(swallow);
      break;
    case 'document':
    case 'document_file':
      void import('@src/components/assets/editor/document-file/DocumentFileViewer').catch(swallow);
      break;
    case 'agent_trace':
      void import('@src/components/assets/editor/agent-trace/AgentTraceAssetEditor').catch(swallow);
      break;
    case 'dynamic_workflow':
      void import('@src/components/assets/editor/dynamic-workflow/DynamicWorkflowAssetEditor').catch(swallow);
      break;
    case 'usage_report':
      void import('@src/components/assets/editor/usage-report/UsageReportAssetEditor').catch(swallow);
      break;
    case 'asset_cleanup_report':
      void import('@src/components/assets/editor/asset-cleanup/AssetCleanupReportAssetEditor').catch(swallow);
      break;
    case 'journey':
      void import('@src/journey/JourneyViewer').catch(swallow);
      break;
    case 'wizard':
      void import('@src/components/assets/editor/wizard/WizardViewer').catch(swallow);
      break;
    case 'asset_setup':
      void import('@src/components/assets/editor/asset-setup/AssetSetupViewer').catch(swallow);
      break;
    case 'compute_op':
      void import('@src/components/assets/editor/compute-op/ComputeOpViewer').catch(swallow);
      break;
    case 'llm_endpoint':
      void import('@src/components/assets/editor/llm-endpoint/LlmEndpointAssetView').catch(swallow);
      break;
    case 'diagnosis_request':
      void import('@src/components/assets/editor/diagnosis-request/DiagnosisRequestView').catch(swallow);
      break;
    case 'mcp':
      void import('@src/components/assets/editor/mcp/McpViewer').catch(swallow);
      break;
    case 'credential':
      void import('@src/components/credentials-view/CredentialView').catch(swallow);
      break;
    default:
      break;
  }
}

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
      preloadAssetEditor(editorMatch[1]);
    } else if (!hasDisplay) {
      void import('@src/components/assets/AssetsNavigatorSwitch').catch(swallow);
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
