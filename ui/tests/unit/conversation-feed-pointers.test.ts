/** What a conversation draws: its log, then the messages that arrived before the log listed them. */
import { expect, it } from 'vitest';
import { FlowMessage } from '@sdk';
import { feedPointers } from '@src/components/conversation/conversation-messages-query';

/** A message's real id from its short name here, and back. */
const uuid = (name: string) => `00000000-0000-4000-8000-${name.charCodeAt(0).toString().padStart(12, '0')}`;
const names = (pointers: { id: string }[]) => pointers.map(({ id }) => String.fromCharCode(Number(id.slice(-12))));

const message = (name: string, minute: number, delivery_status = 'sent') =>
  new FlowMessage({ id: uuid(name), delivery_status, created_date: `2026-12-31T10:0${minute}:00.000Z` });
const LOG = ['a', 'b'].map((name, i) => ({
  id: uuid(name),
  type: FlowMessage.type,
  ts: `2026-12-31T10:0${i + 1}:00.000Z`,
}));
const LOGGED = new Set(LOG.map((pointer) => pointer.id));
const STORED = [message('a', 1), message('b', 2)];
const drawn = (...messages: FlowMessage[]) => names(feedPointers(LOG, LOGGED, messages));

it('draws a message the log does not list yet, after the log', () => {
  expect(drawn(message('d', 4), message('c', 3), ...STORED)).toEqual(['a', 'b', 'c', 'd']);
});

it('never draws a draft as a message', () => {
  expect(drawn(...STORED, message('mine', 3, 'draft'))).toEqual(['a', 'b']);
  expect(feedPointers([], new Set(), [message('mine', 3, 'draft')])).toEqual([]);
});

it('leaves an older message the log does not list to the log', () => {
  expect(drawn(message('old', 0), ...STORED)).toEqual(['a', 'b']);
});

it('orders a conversation that keeps no log by its messages', () => {
  expect(names(feedPointers([], new Set(), [message('b', 2), message('a', 1)]))).toEqual(['a', 'b']);
});
