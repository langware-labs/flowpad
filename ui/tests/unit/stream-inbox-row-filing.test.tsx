/**
 * What a filed Stream Inbox row offers: the group mark with Ungroup, the project chip with its list, and
 * dropping one row on another. All three end in the same two calls.
 */
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const h = vi.hoisted(() => ({
  group: vi.fn().mockResolvedValue(undefined),
  applyProject: vi.fn().mockResolvedValue({ saved: true, wasReplacement: false }),
  entities: {} as Record<string, unknown>,
  projects: [] as unknown[],
}));
vi.mock('@src/components/stream-inbox-view/stream-inbox-api', () => ({ groupConversation: h.group }));
vi.mock('@src/components/conversation/apply-project-choice', () => ({ applyProjectToConversation: h.applyProject }));
vi.mock('@src/hooks/entity-hooks', () => ({ useEntity: (typeId: { id: string }) => ({ data: h.entities[typeId.id] }) }));
vi.mock('@src/hooks/use-projects', () => ({ useProjects: () => ({ projects: h.projects }) }));
vi.mock('@src/hooks/use-project-name', () => ({ useProject: (id: string) => h.entities[id] ?? null }));
vi.mock('@src/components/icons/EntityIconPicker', () => ({ canSetIcon: () => false }));

const PARENT = '11111111-1111-4111-8111-111111111111';
const CHILD = '22222222-2222-4222-8222-222222222222';
const P1 = '33333333-3333-4333-8333-333333333333';
const P2 = '44444444-4444-4444-8444-444444444444';

import { GroupMark, RowProjectChip, UngroupDropZone, useGroupDrag } from '@src/components/stream-inbox-view/row-filing';

function Row({ id, parentId = null, hasChildren = false }: { id: string; parentId?: string | null; hasChildren?: boolean }) {
  const drag = useGroupDrag(true, { id, parentId, hasChildren });
  return <div data-testid={id} data-over={drag.over} {...drag.handlers} />;
}
const transfer = { setData: vi.fn(), effectAllowed: '', dropEffect: '' };
const dragOnto = (from: string, to: string) => {
  fireEvent.dragStart(screen.getByTestId(from), { dataTransfer: transfer });
  fireEvent.dragOver(screen.getByTestId(to), { dataTransfer: transfer });
  fireEvent.drop(screen.getByTestId(to), { dataTransfer: transfer });
  fireEvent.dragEnd(screen.getByTestId(from));
};

beforeEach(() => {
  vi.clearAllMocks();
  h.entities = { [PARENT]: { title: 'Review PR 214' }, [P1]: { id: P1, displayName: 'shop-api' } };
  h.projects = [{ id: P1, displayName: 'shop-api' }, { id: P2, displayName: 'web-store' }, { id: 'p3', displayName: 'tmp', scratch: true }];
});
afterEach(() => cleanup());

describe('a filed Stream Inbox row', () => {
  it('names its group on the mark, and Ungroup takes it out', async () => {
    render(<GroupMark conversationId={CHILD} parentId={PARENT} />);
    const mark = screen.getByTestId('stream-inbox-row-group-mark');
    expect(mark.getAttribute('title')).toBe('Grouped under Review PR 214');
    await userEvent.click(mark);
    await userEvent.click(await screen.findByTestId('stream-inbox-row-ungroup'));
    expect(h.group).toHaveBeenCalledWith(CHILD, null);
  });

  it('lists the projects with the current one, and No project clears it', async () => {
    render(<RowProjectChip conversationId="c" projectId={P1} />);
    await userEvent.click(screen.getByTestId('stream-inbox-row-project'));
    expect((await screen.findAllByRole('menuitem')).map((item) => item.textContent)).toEqual(['shop-api', 'web-store', 'No project']);
    await userEvent.click(screen.getByText('web-store'));
    expect(h.applyProject).toHaveBeenCalledWith('c', expect.objectContaining({ id: P2 }));
    await userEvent.click(screen.getByTestId('stream-inbox-row-project'));
    await userEvent.click(await screen.findByTestId('stream-inbox-row-no-project'));
    expect(h.applyProject).toHaveBeenLastCalledWith('c', null);
  });

  it('joins the row it is dropped on, a child standing for its parent, and refuses what a group cannot hold', () => {
    render(
      <>
        <Row id="a" />
        <Row id="b" />
        <Row id="parent" hasChildren />
        <Row id="child" parentId="parent" />
        <UngroupDropZone />
      </>,
    );
    dragOnto('a', 'b');
    dragOnto('a', 'child');
    expect(h.group.mock.calls).toEqual([['a', 'b'], ['a', 'parent']]);
    h.group.mockClear();
    dragOnto('parent', 'a'); // a parent stays a parent
    dragOnto('child', 'parent'); // already there
    dragOnto('a', 'a');
    expect(h.group).not.toHaveBeenCalled();

    expect(screen.queryByTestId('stream-inbox-ungroup-drop')).toBeNull();
    fireEvent.dragStart(screen.getByTestId('child'), { dataTransfer: transfer });
    fireEvent.drop(screen.getByTestId('stream-inbox-ungroup-drop'), { dataTransfer: transfer });
    expect(h.group).toHaveBeenCalledWith('child', null);
  });
});
