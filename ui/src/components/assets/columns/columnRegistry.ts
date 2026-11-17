import React, { ReactNode } from 'react';
import type { SearchRow } from '@src/hooks/search-row';
import { pathCell, truncCell } from './columnHelpers';

export interface ColumnDef {
  key: string;
  header: string;
  render: (row: SearchRow) => ReactNode;
  width?: number;
}

function subAgentLocationCell(r: SearchRow): ReactNode {
  const path = r.asset_ref || '';
  const claudeIdx = path.indexOf('/.claude/agents/');
  if (claudeIdx <= 0) return '—';
  const prefix = path.slice(0, claudeIdx);
  const parts = prefix.split('/').filter(Boolean);
  const label = parts[parts.length - 1] || prefix;
  return React.createElement('span', { title: prefix }, label);
}

const pathColumn = (header: string): ColumnDef => ({ key: 'asset_ref', header, render: (r) => pathCell(r.asset_ref) });

/** The type-specific columns of the assets table, per entity type. */
const TYPE_COLUMNS: Record<string, ColumnDef[]> = {
  // `subagent` reads `/.claude/agents/`, the provider-owned path a SubAgent lives at. The
  // launchable `agent` type is a different asset (agentic-assets/agent/<name>/agent.json).
  subagent: [{ key: 'location', header: 'Location', render: subAgentLocationCell }],
  agent: [
    { key: 'model', header: 'Model', render: (r) => (r as { model?: string }).model || '—' },
    { key: 'worker_type', header: 'Worker', render: (r) => (r as { worker_type?: string }).worker_type || '—' },
  ],
  bookmark: [{ key: 'work_dir', header: 'Work Dir', render: (r) => (r.work_dir ? pathCell(r.work_dir) : '—') }],
  claude_md: [{ key: 'asset_ref', header: 'File', render: (r) => pathCell(r.file_path || r.asset_ref) }],
  claude_memory: [pathColumn('File')],
  claude_rules: [pathColumn('File')],
  project: [pathColumn('Path')],
  skill: [
    { key: 'description', header: 'Description', render: (r) => truncCell(r.description, 60) },
    pathColumn('Location'),
  ],
  task: [{ key: 'title', header: 'Title', render: (r) => truncCell(r.title, 50) }],
};

export function getColumns(type: string): ColumnDef[] {
  return TYPE_COLUMNS[type] ?? [];
}
