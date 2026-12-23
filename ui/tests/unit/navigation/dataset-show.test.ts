import { expect, it } from 'vitest';
import { DockPointer } from '@src/navigation/DockPointer';
import { dockForDisplayTarget } from '@src/navigation/display-target-pointer';
import { activeDisplayDock } from '@src/navigation/open-active-display';
import { placeDockInProject } from '@src/navigation/present-dock-tab';
import { ViewType } from '@src/types/ViewType';

const projectId = 'dd682350-c185-52c9-a92b-d0667141b069';
const id = 'eac52f9b-0542-4232-89cb-58b79900ab52';
const subject = `dataset-${id}`;
const editor = 'micro_app-74f0dbd6-e748-5747-b2ff-b7bf9e47c269';

// /show attaches the top-ranked editor to the pathless entity (test_show_placement.py).
const target = { kind: 'entity', type: 'dataset', id, typeid: subject, name: 'Company Research', editor_typeid: editor };

it('routes a dataset to its viewer beside the session', () => {
  const dock = dockForDisplayTarget(target);
  expect(dock).toMatchObject({ viewType: ViewType.APP, pointer: editor, options: { subject } });
});

it('routes a dataset to its viewer in Vibe', () => {
  const host = 'agentic_process-45a3bb34-5106-469c-bc02-ff40b421312e';
  const dock = activeDisplayDock(target, { host, projectId });
  expect(dock).toMatchObject({ viewType: ViewType.APP, pointer: editor, options: { subject } });
});

// An explicitly addressed viewer reaches tab placement even when entity routing fails.
function editorTab(subject: string) {
  const dock = dockForDisplayTarget({ kind: 'dock', view_type: ViewType.APP, pointer: editor, options: { subject } });
  return placeDockInProject(dock!, projectId);
}

it('restores the dataset when reopening its viewer tab', () => {
  const tab = editorTab(subject);
  expect(tab.options?.subject).toBe(subject);
  const restored = DockPointer.fromJSON(tab.toJSON()!);
  expect(restored?.options?.subject).toBe(subject);
});

it('keeps two datasets in the same viewer in separate tabs', () => {
  const other = editorTab('dataset-b1119f21-3c0e-4f77-8a1d-2f5c7d9e0011');
  expect(editorTab(subject).tabHash).not.toBe(other.tabHash);
});
