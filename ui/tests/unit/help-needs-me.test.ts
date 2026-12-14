/**
 * The help button counts only what waits on me (2026-12-02: a request I had answered stayed in the
 * count). `splitHelpRows` decides it from real Task rows — the same function the button renders from.
 */
import { describe, expect, it } from 'vitest';
import { Conversation, Task } from '@sdk';
import { TaskStatus } from '@src/components/task-bar/task-utils';
import {
  OPEN_DESK_TICKETS,
  OPEN_PLAIN_TASKS,
  VIBE_HELP_TASKS,
  pendingTaskGroups,
  splitHelpRows,
  staffTicketsOnMe,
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

  it('a request is in exactly one tab: the rest waits on the other side', () => {
    const incoming = [row('asked', TaskStatus.TO_DO), row('answered', TaskStatus.WAITING_REPLY)];
    const mine = [row('quiet', TaskStatus.TO_DO), row('check-the-fix', TaskStatus.WAITING_REPLY)];
    const tickets = [{ unread: 0 }, { unread: 1 }];
    const others = splitHelpRows(mine, incoming, tickets, false);
    expect(others.incoming.map((r) => r.task.id)).toEqual(['answered']);
    expect(others.outgoing.map((r) => r.task.id)).toEqual(['quiet']);
    expect(others.tickets).toEqual([{ unread: 0 }]);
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
  if (node.op === '$NE') return row[a as string] !== b;
  if (node.op === '$IN') return (b as unknown[]).includes(row[a as string]);
  if (node.op === '$NIN') return !(b as unknown[]).includes(row[a as string]);
  if (node.op === '$OR') return (node.operands as Node[]).some((n) => answers(n, row));
  if (node.op === '$AND') return (node.operands as Node[]).every((n) => answers(n, row));
  throw new Error(`help-needs-me: teach answers() the operator ${node.op}`);
}

const matches = (request: { queryKey: string }, row: Record<string, unknown>) =>
  answers(JSON.parse(request.queryKey).filter?.match as Node | undefined, row);

function waitsOn(fields: Record<string, unknown>): string[] {
  const task = Object.assign(new Task(), { id: 't', title: 't', status: TaskStatus.TO_DO, ...fields });
  const [help, plain] = [VIBE_HELP_TASKS, OPEN_PLAIN_TASKS].map((request) =>
    matches(request, task as unknown as Record<string, unknown>) ? [task] : [],
  );
  return [ERAN, AMI].filter((me) => {
    const { open, asked, local } = pendingTaskGroups(help, plain, me);
    const s = splitHelpRows(vibeTaskRows(open, []).rows, vibeTaskRows(asked, []).rows, []);
    return s.incoming.length + s.outgoing.length + local.length > 0;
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

  it('a Task-it task waits on the person I assign it to; kept to myself it waits on me', () => {
    expect(waitsOn({ kind: 'standard', remote: true, reporter: ERAN, assignee: AMI })).toEqual([AMI]);
    expect(waitsOn({ kind: 'standard', reporter: ERAN, assignee: ERAN })).toEqual([ERAN]);
  });

  it('a task I gave myself is my own even when the hub holds it, not one I asked', () => {
    const task = Object.assign(new Task(), { id: 't', title: 't', status: TaskStatus.TO_DO });
    Object.assign(task, { kind: 'standard', remote: true, reporter: ERAN, assignee: ERAN });
    const { open, asked, local } = pendingTaskGroups([], [task], ERAN);
    expect([open, asked, local]).toEqual([[], [], [task]]);
  });

  it('a person is their hub user id: a task with ids and no emails waits on its assignee', () => {
    const task = Object.assign(new Task(), { id: 't', title: 't', status: TaskStatus.TO_DO });
    Object.assign(task, { kind: 'standard', remote: true, reporter_id: 'u-ami', assignee_id: 'u-eran' });
    const seenBy = (me: { user_id: string; email: string }) => pendingTaskGroups([], [task], me);
    expect(seenBy({ user_id: 'u-eran', email: ERAN }).asked).toEqual([task]);
    expect(seenBy({ user_id: 'u-ami', email: AMI }).open).toEqual([task]);
    expect(seenBy({ user_id: 'u-ami', email: AMI }).asked).toEqual([]);
    // The id decides even when an email on the row says otherwise (an address changed, a stale copy).
    Object.assign(task, { assignee: AMI });
    expect(seenBy({ user_id: 'u-eran', email: ERAN }).asked).toEqual([task]);
  });
});

/** A task of this machine only is seen by one person: the one whose machine it is. */
const onMyMachine = (fields: Record<string, unknown>) => waitsOn({ kind: 'standard', ...fields }).includes(ERAN);

describe('a task of this machine only waits on me while it is mine', () => {
  it('assigned to me, or to nobody: mine', () => {
    expect(onMyMachine({ assignee: ERAN })).toBe(true);
    expect(onMyMachine({})).toBe(true);
  });

  it('assigned to someone else, done, an agent\'s or a group member row: not mine', () => {
    expect(onMyMachine({ assignee: AMI })).toBe(false);
    expect(onMyMachine({ assignee: ERAN, status: TaskStatus.DONE })).toBe(false);
    expect(onMyMachine({ owner: 'subagent:general-worker' })).toBe(false);
    expect(onMyMachine({ assignee: ERAN, parent_id: 'group-task' })).toBe(false);
  });
});

describe('a desk ticket waits on me as staff until someone else has it', () => {
  const ME = 'u-eran';
  const onMe = (fields: Record<string, unknown>) => {
    const ticket = Object.assign(new Conversation(), { id: 't', channel: 'helpdesk', status: 'open', initiated_by: 'u-guest', ...fields });
    const listed = matches(OPEN_DESK_TICKETS, ticket as unknown as Record<string, unknown>) ? [ticket] : [];
    return staffTicketsOnMe(listed, ME).length > 0;
  };

  it('nobody picked it up, or I did: on me', () => {
    expect(onMe({})).toBe(true);
    expect(onMe({ picked_up_by: [ME], staffed: true })).toBe(true);
  });

  it('another staffer picked it up, it is closed or archived, or I opened it: not on me', () => {
    expect(onMe({ picked_up_by: ['u-gadi'], staffed: true })).toBe(false);
    expect(onMe({ status: 'closed' })).toBe(false);
    expect(onMe({ archived: true })).toBe(false);
    expect(onMe({ initiated_by: ME })).toBe(false);
  });
});
