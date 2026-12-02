/**
 * The help button counts only what waits on me (2026-12-02: a request I had answered stayed in the
 * count). `splitHelpRows` decides it from real Task rows — the same function the button renders from.
 */
import { describe, expect, it } from 'vitest';
import { Task } from '@sdk';
import { TaskStatus } from '@src/components/task-bar/task-utils';
import { splitHelpRows, type VibeTaskRow } from '@src/hooks/use-my-vibe-tasks';

const row = (id: string, status: string, unread = 0): VibeTaskRow => ({
  task: Object.assign(new Task(), { id, status, title: id }),
  conversationId: `c-${id}`,
  unread,
});

describe('splitHelpRows', () => {
  it('an answered request asked of me waits for them: not counted, still open', () => {
    const incoming = [row('asked', TaskStatus.TO_DO), row('answered', TaskStatus.WAITING_REPLY)];
    const s = splitHelpRows([], incoming, []);
    expect(s.needsMeIncoming.map((r) => r.task.id)).toEqual(['asked']);
    expect(s.needsMe).toBe(1);
  });

  it('a request I asked waits on me when the helper replied last, or wrote and I did not read', () => {
    const mine = [
      row('quiet', TaskStatus.TO_DO),
      row('helper-replied', TaskStatus.WAITING_REPLY),
      row('unread', TaskStatus.IN_PROGRESS, 2),
    ];
    const s = splitHelpRows(mine, [], []);
    expect(s.needsMeOutgoing.map((r) => r.task.id)).toEqual(['helper-replied', 'unread']);
  });

  it('a desk ticket counts only with an unread reply', () => {
    const s = splitHelpRows([], [], [{ unread: 0 }, { unread: 1 }]);
    expect(s.needsMeTickets).toHaveLength(1);
    expect(s.needsMe).toBe(1);
  });

  it("Shani's case: 4 open, the answered one drops the badge to 3", () => {
    const incoming = [
      row('shani', TaskStatus.WAITING_REPLY),
      row('ami-1', TaskStatus.TO_DO),
      row('ami-2', TaskStatus.TO_DO),
      row('gmail', TaskStatus.TO_DO),
    ];
    expect(splitHelpRows([], incoming, []).needsMe).toBe(3);
  });
});
