/**
 * DynamicWorkflowAssetEditor: reads the script into an editable buffer, Save
 * writes via fsRef.write, and Run starts a worker on the workflow. The header
 * and notifications are external surfaces — mocked so the test exercises only
 * this component's read/edit/save/run wiring (slick P7: <15-line-spirit, real
 * component, no business-logic mocks).
 */
import { describe, it, expect, vi } from 'vitest';
import { render, screen, fireEvent, waitFor } from '@testing-library/react';

vi.mock('@src/components/assets/editor/AssetEditorHeader', () => ({
  AssetEditorHeader: ({ actions }: { actions?: React.ReactNode }) => <div>{actions}</div>,
}));
vi.mock('@src/notifications', () => ({ notify: { success: vi.fn(), error: vi.fn() } }));
const start = vi.hoisted(() => vi.fn(async (_item: unknown, _what: { prompt: () => Promise<string>; pty_mode: boolean }) => null));
vi.mock('@src/components/workers/context-worker', () => ({ useStartWorker: () => ({ start, starting: false }) }));
// The "runs of this entity" panel is the shared surface (SubAgent/Skill reuse it) —
// mock it to record the props this editor mounts it with.
const panelProps: Record<string, unknown> = {};
vi.mock('@src/components/entity-execution-panel/EntityExecutionPanel', () => ({
  EntityExecutionPanel: (props: Record<string, unknown>) => {
    Object.assign(panelProps, props);
    return <div data-testid="exec-panel" />;
  },
}));

import { ProcessKind } from '@sdk';
import { DynamicWorkflowAssetEditor } from '@src/components/assets/editor/dynamic-workflow/DynamicWorkflowAssetEditor';

function stubs(script: string) {
  const write = vi.fn().mockResolvedValue(undefined);
  const markEdit = vi.fn();
  const fsRef = { path: '/p/.claude/workflows/demo.js', read: vi.fn().mockResolvedValue(script), write } as never;
  const workflow = {
    id: 'dw1', type: 'dynamic_workflow', name: 'demo', description: 'a demo', runPrompt: 'Run the script', markEdit,
    typeId: { type: 'dynamic_workflow', id: 'dw1', toString: () => 'dynamic_workflow-dw1' },
  } as never;
  return { fsRef, workflow, write, markEdit };
}

describe('DynamicWorkflowAssetEditor', () => {
  it('loads the script, saves edits, and runs', async () => {
    const { fsRef, workflow, write, markEdit } = stubs('export const meta = { name: "demo" }');
    render(<DynamicWorkflowAssetEditor fsRef={fsRef} workflow={workflow} />);

    const ta = await screen.findByTestId('dw-script');
    await waitFor(() => expect(ta.value).toContain('export const meta'));

    fireEvent.change(ta, { target: { value: 'return { ok: true }' } });
    expect(markEdit).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByTestId('dw-save'));
    await waitFor(() => expect(write).toHaveBeenCalledWith('return { ok: true }'));

    fireEvent.click(screen.getByTestId('dw-run'));
    fireEvent.click(screen.getByTestId('dw-run-headless'));
    await waitFor(() => expect(start).toHaveBeenCalledTimes(2));
    expect(start.mock.calls.map(([item, what]) => [String(item), what.pty_mode])).toEqual([
      ['dynamic_workflow-dw1', true],
      ['dynamic_workflow-dw1', false],
    ]);
    expect(await start.mock.calls[0][1].prompt()).toBe('Run the script');
  });

  it('mounts the shared runs panel keyed by the workflow typeId (Execution)', async () => {
    const { fsRef, workflow } = stubs('export const meta = {}');
    render(<DynamicWorkflowAssetEditor fsRef={fsRef} workflow={workflow} />);
    await screen.findByTestId('exec-panel');
    expect(panelProps.target).toBe('dynamic_workflow-dw1');
    expect(panelProps.processType).toBe(ProcessKind.Execution);
  });
});
