import { describe, expect, it } from 'vitest';
import { Task, TypeId, type Conversation, type FlowMessage, type SourceItem } from '@sdk';
import { taskParticipants, threadTaskRef } from '@src/components/conversation/TaskParticipantsLine';
import { taskAccess } from '@src/components/conversation/task-it';

describe('Task discussion header', () => {
  it('lists each person once and recognizes their account or address when picked again', () => {
    const user = { user_id: 'one', email: 'One@example.org' };
    const { people, includes } = taskParticipants([
      { ...user, roles: ['reader'] },
      { user_id: 'one', roles: ['runner'] },
      { email: 'one@EXAMPLE.ORG' },
      { user_id: 'two' },
    ]);
    expect(people.map((p) => p.user_id)).toEqual(['one', 'two']);
    expect(includes({ user_id: 'one' })).toBe(true);
    expect(includes({ email: 'one@example.org' })).toBe(true);
    expect(includes({ email: 'another@example.org' })).toBe(false);
  });

  it('requires a task reference matching the opening message, source and thread', () => {
    const task = new TypeId(Task.type, '6a7b10ab-2527-47ae-9fad-d62192872a68');
    const conversation = { id: 'c', isChannel: true, channel_source_id: 's' } as Conversation;
    const root = { conversation_id: 'c', source_item_id: 'i', sharedContextEntities: [task] } as FlowMessage;
    const item = { id: 'i', data_source_id: 's', thread_key: task.id } as SourceItem;
    expect(threadTaskRef(conversation, root, item)).toBe(task);
    expect(threadTaskRef(conversation, root, { ...item, thread_key: 'other' } as SourceItem)).toBeNull();
    expect(threadTaskRef(conversation, root, { ...item, data_source_id: 'other' } as SourceItem)).toBeNull();
    expect(threadTaskRef({ ...conversation, isChannel: false } as Conversation, root, item)).toBeNull();
  });

  it('distinguishes task access from assignment, including permission to return to the opener', () => {
    const task = { remote: true, assignee: 'ed@example.org', reporter: 'opener@example.org' } as Task;
    const permissions = (roles: string[], available = true) => taskAccess(task, task.assignee, roles, available);
    expect(permissions(['editor'])).toEqual({ canAdd: false, canAssign: false, canEdit: true, handBack: true });
    expect(permissions(['reader', 'runner'])).toEqual({
      canAdd: false,
      canAssign: false,
      canEdit: false,
      handBack: false,
    });
    expect(permissions(['admin'])).toMatchObject({ canAdd: true, canAssign: true });
    expect(permissions(['owner'], false)).toMatchObject({ canAdd: false, canAssign: false });
    expect(permissions([])).toMatchObject({ canAdd: false, canAssign: false });
  });
});
