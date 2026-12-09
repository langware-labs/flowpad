/**
 * The help button counts only what waits on me (2026-12-02: a request I had answered stayed in the
 * count). `splitHelpRows` decides it from real Task rows — the same function the button renders from.
 */
import { describe, expect, it } from 'vitest';
import { Task } from '@sdk';
import { TaskStatus } from '@src/components/task-bar/task-utils';
import {
  SHARED_PLAIN_TASKS,
  VIBE_HELP_TASKS,
  incomingHelpTasks,
  openHelpTasks,
  splitHelpRows,
  vibeTaskRows,
  type VibeTaskRow,
} from '@src/hooks/use-my-vibe-tasks';

const row = (id: string, status: string, unread = 0): VibeTaskRow => ({
  task: Object.assign(new Task(), { id, status, title: id }),
  conversationId: `c-${id}`,
  unread,
});

describe('splitHelpRows', () => {
  it('an answered request asked of me waits for them: not counted, still open', () => {
    const incoming = [row('asked', TaskStatus.TO_DO), row('answered', TaskStatus.WAITING_REPLY)];
    const s = splitHelpRows([], incoming, []);
    expect(s.incoming.map((r) => r.task.id)).toEqual(['asked']);
    expect(s.incoming).toHaveLength(1);
  });

  it('a request I asked waits on me only when the helper handed it back — an unread chat message is not a turn', () => {
    const mine = [
      row('quiet', TaskStatus.TO_DO),
      row('check-the-fix', TaskStatus.WAITING_REPLY),
      row('unread', TaskStatus.IN_PROGRESS, 2),
    ];
    const s = splitHelpRows(mine, [], []);
    expect(s.outgoing.map((r) => r.task.id)).toEqual(['check-the-fix']);
  });

  it('a desk ticket counts only with an unread reply', () => {
    const s = splitHelpRows([], [], [{ unread: 0 }, { unread: 1 }]);
    expect(s.tickets).toHaveLength(1);
  });

  it("Shani's case: 4 open, the answered one drops the badge to 3", () => {
    const incoming = [
      row('shani', TaskStatus.WAITING_REPLY),
      row('ami-1', TaskStatus.TO_DO),
      row('ami-2', TaskStatus.TO_DO),
      row('gmail', TaskStatus.TO_DO),
    ];
    expect(splitHelpRows([], incoming, []).incoming).toHaveLength(3);
  });
});

/**
 * The rule: an open task two people share waits on exactly one of them.
 * `waitsOn` is the button's own path — the hook's query, then its selection — for each person.
 */

const ERAN = 'eran@x.com';
const AMI = 'ami@x.com';

type Node = { op: string; operands: unknown[] };
/** The backend's answer to the hook's query, for the operators a task query uses. */
function answers(node: Node | undefined, row: Record<string, unknown>): boolean {
  if (!node) return true;
  const [a, b] = node.operands;
  if (node.op === '$EQ') return row[a as string] === b;
  if (node.op === '$IN') return (b as unknown[]).includes(row[a as string]);
  if (node.op === '$OR') return (node.operands as Node[]).some((n) => answers(n, row));
  if (node.op === '$AND') return (node.operands as Node[]).every((n) => answers(n, row));
  throw new Error(`help-needs-me: teach answers() the operator ${node.op}`);
}

function waitsOn(fields: Record<string, unknown>): string[] {
  const task = Object.assign(new Task(), { id: 't', title: 't', status: TaskStatus.TO_DO, ...fields });
  const asked = [VIBE_HELP_TASKS, SHARED_PLAIN_TASKS].some((request) =>
    answers(JSON.parse(request.queryKey).filter?.match as Node | undefined, task as unknown as Record<string, unknown>),
  );
  const tasks = asked ? [task] : [];
  return [ERAN, AMI].filter((me) => {
    const s = splitHelpRows(
      vibeTaskRows(openHelpTasks(tasks, me), []).rows,
      vibeTaskRows(incomingHelpTasks(tasks, me), []).rows,
      [],
    );
    return s.incoming.length + s.outgoing.length > 0;
  });
}

describe('an open shared task waits on exactly one person', () => {
  it('a help task asked of the other person waits on them (the working case)', () => {
    expect(waitsOn({ kind: 'vibe', reporter: AMI, assignee: ERAN })).toEqual([ERAN]);
  });

  it('a task its asker took back waits on the asker', () => {
    expect(waitsOn({ kind: 'vibe', reporter: AMI, assignee: AMI })).toEqual([AMI]);
  });

  it('a plain task assigned to someone waits on them', () => {
    expect(waitsOn({ kind: 'standard', remote: true, reporter: AMI, assignee: ERAN })).toEqual([ERAN]);
  });

  it('a Task-it task waits on the person I assign it to; kept to myself it is nobody else\'s turn', () => {
    expect(waitsOn({ kind: 'standard', remote: true, reporter: ERAN, assignee: AMI })).toEqual([AMI]);
    expect(waitsOn({ kind: 'standard', reporter: ERAN, assignee: ERAN })).toEqual([]);
  });
});
