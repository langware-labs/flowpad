/** A stream inbox page is answered by the backend: the view's clause, the keyset and the size ride
 *  in the query, and the same query decides which pushed rows join a live page. */
import { afterEach, describe, expect, it } from 'vitest';
import { Conversation, TypeId, User } from '@sdk';
import { setSupportedPagesForHubMode } from '@sdk/utils/hub-runtime';
import { compareConversationsByRecency } from '@src/components/conversation/conversation-category';
import {
  conversationsPageRequest,
  newerBoundaryRequest,
  newerPageBefore,
  STREAM_INBOX_PAGE_SIZE,
} from '@src/components/stream-inbox-view/channel-owner';

const OWNER = new TypeId(User.type, '11111111-1111-4111-8111-111111111111');
const scope = { owner: OWNER };
const row = (fields: Record<string, unknown>) => ({
  owner: OWNER.toString(),
  updated_date: '2026-10-10T00:00:00.000Z',
  ...fields,
});

describe('conversationsPageRequest', () => {
  it('is the latest page, newest first, 100 rows', () => {
    const q = conversationsPageRequest(scope, 'all', null).query!;
    expect(STREAM_INBOX_PAGE_SIZE).toBe(100);
    expect(q.limit).toBe(100);
    expect(q.order_by).toEqual([{ updated_date: 'desc' }, { id: 'asc' }]);
  });

  it('all hides archived rows, keeps rows the recompute has not stamped', () => {
    const q = conversationsPageRequest(scope, 'all', null).query!;
    expect(q.validate(row({ archived: false }))).toBe(true);
    expect(q.validate(row({}))).toBe(true);
    expect(q.validate(row({ archived: true }))).toBe(false);
  });

  it('channel marks narrow the page itself to the picked sources, so a filtered page is full', () => {
    const narrowed = { owner: OWNER, sourceIds: ['src-slack'] };
    const page = conversationsPageRequest(narrowed, 'all', null).query!;
    expect(page.validate(row({ channel_source_id: 'src-slack' }))).toBe(true);
    expect(page.validate(row({ channel_source_id: 'src-mail' }))).toBe(false);
    // The newer-page boundary is asked of the same narrowed rows, so Newer pages agree.
    const above = newerBoundaryRequest(narrowed, 'all', '2026-10-01T00:00:00.000Z').query!;
    expect(above.validate(row({ channel_source_id: 'src-mail' }))).toBe(false);
    // No pick is the whole stream inbox.
    expect(conversationsPageRequest(scope, 'all', null).query!.validate(row({ channel_source_id: 'src-mail' }))).toBe(
      true,
    );
  });

  it('the Diagnosis mark narrows to the conversations on that channel, alone or beside a source', () => {
    const diagnosis = conversationsPageRequest({ owner: OWNER, channels: ['diagnosis'] }, 'all', null).query!;
    expect(diagnosis.validate(row({ channel: 'diagnosis' }))).toBe(true);
    expect(diagnosis.validate(row({ channel: 'flowpad' }))).toBe(false);
    const both = conversationsPageRequest(
      { owner: OWNER, sourceIds: ['src-slack'], channels: ['diagnosis'] },
      'all',
      null,
    ).query!;
    expect(both.validate(row({ channel: 'diagnosis' }))).toBe(true);
    expect(both.validate(row({ channel: 'slack', channel_source_id: 'src-slack' }))).toBe(true);
    expect(both.validate(row({ channel: 'gmail', channel_source_id: 'src-mail' }))).toBe(false);
  });

  it('a conversation deleted on the hub is not listed; a row kept here (no deleted_at) is', () => {
    const q = conversationsPageRequest(scope, 'all', null).query!;
    expect(q.validate(row({}))).toBe(true);
    expect(q.validate(row({ deleted_at: '2026-10-20T00:00:00.000Z' }))).toBe(false);
  });

  it('unread and archived are their own pages', () => {
    const unread = conversationsPageRequest(scope, 'unread', null).query!;
    expect(unread.validate(row({ archived: false, is_unread: true }))).toBe(true);
    expect(unread.validate(row({ archived: false, is_unread: false }))).toBe(false);
    expect(unread.validate(row({ archived: true, is_unread: true }))).toBe(false);
    const archived = conversationsPageRequest(scope, 'archived', null).query!;
    expect(archived.validate(row({ archived: true }))).toBe(true);
    expect(archived.validate(row({ archived: false }))).toBe(false);
  });

  it('starred is the starred conversations, archived or not, paged by the same keyset', () => {
    const starred = conversationsPageRequest(scope, 'starred', '2026-10-15T00:00:00.000Z', ['c1']).query!;
    expect(starred.validate(row({ id: 'c1', archived: true }))).toBe(true);
    expect(starred.validate(row({ id: 'c2' }))).toBe(false);
    expect(starred.validate(row({ id: 'c1', updated_date: '2026-10-20T00:00:00.000Z' }))).toBe(false);
  });

  it('an older page lists only rows older than its bound, so a new arrival never joins it', () => {
    const q = conversationsPageRequest(scope, 'all', '2026-10-10T00:00:00.000Z').query!;
    expect(q.validate(row({ updated_date: '2026-10-09T00:00:00.000Z' }))).toBe(true);
    expect(q.validate(row({ updated_date: '2026-10-15T00:00:00.000Z' }))).toBe(false);
  });

  it('another owner never lands on the page', () => {
    const q = conversationsPageRequest(scope, 'all', null).query!;
    expect(q.validate(row({ owner: 'agent-22222222-2222-4222-8222-222222222222' }))).toBe(false);
  });

  it("a help-desk ticket lands on the user's page even when a desk agent owns it", () => {
    const q = conversationsPageRequest(scope, 'all', null).query!;
    const agent = 'agent-22222222-2222-4222-8222-222222222222';
    expect(q.validate(row({ owner: agent, kind: 'helpdesk' }))).toBe(true);
    expect(q.validate(row({ owner: agent, kind: 'direct' }))).toBe(false);
  });
});

describe('newerBoundaryRequest', () => {
  it('reads the page of rows above the newest row by keyset, oldest first — no offset', () => {
    const q = newerBoundaryRequest(scope, 'all', '2026-10-10T00:00:00.000Z').query!;
    expect([q.limit, q.offset]).toEqual([STREAM_INBOX_PAGE_SIZE, undefined]);
    expect(q.order_by).toEqual([{ updated_date: 'asc' }, { id: 'asc' }]);
    expect(q.validate(row({ updated_date: '2026-10-11T00:00:00.000Z' }))).toBe(true);
    expect(q.validate(row({ updated_date: '2026-10-09T00:00:00.000Z' }))).toBe(false);
    const wire = JSON.stringify(q.toJSON());
    expect(wire).not.toContain('offset');
  });

  it('bounds the newer page just past the last row above, or is now when no full page is above', () => {
    const above = Array.from({ length: STREAM_INBOX_PAGE_SIZE }, (_, i) => ({
      recency: new Date(Date.UTC(2026, 9, 11, 0, 0, i)).toISOString(),
    }));
    expect(newerPageBefore(above, true)).toBe('2026-10-11T00:01:39.001Z');
    expect(newerPageBefore(above, false)).toBeNull();
    expect(newerPageBefore(above.slice(1), true)).toBeNull();
  });
});

describe('a row is as recent as its newest message', () => {
  afterEach(() => setSupportedPagesForHubMode(['desk', 'hub']));
  const READ = '2026-11-18T08:42:37.000Z'; // the hub re-saved the conversation: its recipient read the message
  const SENT = '2026-11-16T20:36:00.000Z';
  const [A, B] = ['aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa', 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb'];

  it("the hub's row shows and sorts by latest_message_at, never its updated_date", () => {
    const read = new Conversation({ id: A, updated_date: READ, latest_message_at: SENT });
    const newer = new Conversation({ id: B, updated_date: SENT, latest_message_at: '2026-11-17T09:00:00.000Z' });
    expect(read.recency).toBe(SENT);
    expect([read, newer].sort(compareConversationsByRecency).map((c) => c.id)).toEqual([B, A]);
    // This computer's row keeps the same time as its updated_date.
    expect(new Conversation({ id: A, updated_date: SENT }).recency).toBe(SENT);
  });

  it('the hub page orders and pages by latest_message_at', () => {
    setSupportedPagesForHubMode(['hub']);
    const page = conversationsPageRequest(scope, 'all', READ).query!;
    expect(page.order_by).toEqual([{ latest_message_at: 'desc' }, { id: 'asc' }]);
    expect(page.validate(row({ updated_date: READ, latest_message_at: SENT }))).toBe(true);
    expect(page.validate(row({ updated_date: SENT, latest_message_at: READ }))).toBe(false);
    expect(newerPageBefore(Array(STREAM_INBOX_PAGE_SIZE).fill({ recency: SENT }), true)).toBe(
      '2026-11-16T20:36:00.001Z',
    );
  });
});
