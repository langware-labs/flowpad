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
  docx: () => import('@src/components/docx-viewer/DocxViewer'),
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
} as const satisfies Partial<Record<`${AssetEditor}`, () => Promise<unknown>>>;

export function preloadEditorModule(editor: string): void {
  const key = (editor === 'video' || editor === 'audio' ? 'image' : editor) as keyof typeof EDITOR_MODULES;
  void EDITOR_MODULES[key]?.().catch(() => undefined);
}
