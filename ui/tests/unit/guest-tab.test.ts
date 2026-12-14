/** A guest tab — content owned by another project than the tab — carries its projects, and opens in its own. */
import { Tab } from '@sdk';
import { isGuestTab, tabItem } from '@src/tabs/tab-row-item';
import { DockPointer } from '@src/navigation/DockPointer';
import { ViewType } from '@src/types/ViewType';
import { describe, expect, it } from 'vitest';

const A = '3a6b1c5e-2f7a-4b8c-9d0e-1f2a3b4c5d6e';
const B = '4a6b1c5e-2f7a-4b8c-9d0e-1f2a3b4c5d6e';

function docTab(id: string, project_id: string | null, target_project_id: string | null): Tab {
  return new Tab({
    id,
    pointer: 'markdown:editor/markdown/typeid/markdown-6a6b1c5e-2f7a-4b8c-9d0e-1f2a3b4c5d6e',
    target_type: 'markdown',
    target_id: '6a6b1c5e-2f7a-4b8c-9d0e-1f2a3b4c5d6e',
    project_id,
    target_project_id,
  } as never);
}

describe('guest tab', () => {
  it('is a guest only when both projects are known and differ', () => {
    expect(isGuestTab({ project_id: A, target_project_id: B })).toBe(true);
    expect(isGuestTab({ project_id: A, target_project_id: A })).toBe(false);
    expect(isGuestTab({ project_id: null, target_project_id: B })).toBe(false);
    expect(isGuestTab({ project_id: A, target_project_id: null })).toBe(false);
  });

  it('names both projects on the chip of a guest tab only', () => {
    expect(tabItem(docTab('5a6b1c5e-2f7a-4b8c-9d0e-1f2a3b4c5d6e', A, B)).guest).toEqual({ projectId: B, homeProjectId: A });
    expect(tabItem(docTab('7a6b1c5e-2f7a-4b8c-9d0e-1f2a3b4c5d6e', A, A)).guest).toBeUndefined();
  });

  it('opens a project-presented guest in its own project', () => {
    const doc = 'editor/markdown/typeid/markdown-6a6b1c5e-2f7a-4b8c-9d0e-1f2a3b4c5d6e';
    const presented = new DockPointer(ViewType.PROJECT, `${A}/${doc}`);
    expect(presented.inOwnProject(B).pointer).toBe(`${B}/${doc}`);
  });
});
