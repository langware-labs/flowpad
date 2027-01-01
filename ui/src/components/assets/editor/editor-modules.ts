import type { AssetEditor } from '@sdk';

/**
 * The ONE table from an asset editor to its lazily loaded module. `AssetEditorRouter`
 * renders from it and `preload-dock-modules` warms it, so the two cannot drift.
 * `video` and `audio` share the media viewer with `image`.
 */
export const EDITOR_MODULES = {
  skill: () => import('./skill/SkillAssetEditor'),
  markdown: () => import('./markdown/PlainMarkdownAssetEditor'),
  html: () => import('@src/components/html-preview/HtmlPreview'),
  mcp_app: () => import('@src/components/mcp-app-preview/McpAppPreview'),
  image: () => import('@src/components/media-viewer/MediaViewer'),
  code: () => import('@src/components/code-editor/CodeEditor'),
  pdf: () => import('@src/components/pdf-viewer/PdfViewer'),
  docx: () => import('./docx/DocxAssetEditor'),
  pptx: () => import('./pptx/PptxAssetEditor'),
  ics: () => import('@src/components/ics-viewer/IcsViewer'),
  archive: () => import('@src/components/archive-preview/ArchivePreview'),
  value: () => import('@src/components/value-viewer/ValueViewer'),
  task: () => import('./task/TaskAssetEditor'),
  agent: () => import('./agent-profile/AgentProfileEditor'),
  app: () => import('./app-profile/AppEditor'),
  spreadsheet: () => import('./spreadsheet/SpreadsheetAssetEditor'),
  chart: () => import('./chart/ChartAssetEditor'),
  deck: () => import('./deck/DeckViewer'),
  document_file: () => import('./document-file/DocumentFileViewer'),
  subagent: () => import('./subagent/SubAgentAssetEditor'),
  deck_template: () => import('./deck-template/DeckTemplateViewer'),
  agent_trace: () => import('./agent-trace/AgentTraceAssetEditor'),
  dynamic_workflow: () => import('./dynamic-workflow/DynamicWorkflowAssetEditor'),
  usage_report: () => import('./usage-report/UsageReportAssetEditor'),
  asset_cleanup_report: () => import('./asset-cleanup/AssetCleanupReportAssetEditor'),
  journey: () => import('@src/journey/JourneyViewer'),
  wizard: () => import('./wizard/WizardViewer'),
  asset_setup: () => import('./asset-setup/AssetSetupViewer'),
  compute_op: () => import('./compute-op/ComputeOpViewer'),
  llm_endpoint: () => import('./llm-endpoint/LlmEndpointAssetView'),
  diagnosis_request: () => import('./diagnosis-request/DiagnosisRequestView'),
  mcp: () => import('./mcp/McpViewer'),
  credential: () => import('@src/components/credentials-view/CredentialView'),
} as const satisfies Partial<Record<`${AssetEditor}`, () => Promise<unknown>>>;

export function preloadEditorModule(editor: string): void {
  const key = (editor === 'video' || editor === 'audio' ? 'image' : editor) as keyof typeof EDITOR_MODULES;
  void EDITOR_MODULES[key]?.().catch(() => undefined);
}
