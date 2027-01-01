/** The rules between a conversation and its app: what it is sent, what it may show, fold and do, and which one it is. */
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { AppAction } from '@sdk/apps/conversation-app';
import { Conversation, type IConversation } from '@sdk/entities/conversation';
import { FlowMessage } from '@sdk/entities/flow-message';
import { runAction, type ActionContext } from '@src/components/conversation-app/actions';
import { activeAppOf } from '@src/components/conversation-app/active-app';
import { AppFeed } from '@src/components/conversation-app/feed';
import { foldFeed, isFoldedRun, mayFold } from '@src/components/conversation-app/fold';
import { offered } from '@src/components/conversation-app/offered';
import { SHIPPED_APPS } from '@src/components/conversation-app/shipped';
import { readShown } from '@src/components/conversation-app/shown';
import { ME, message, OTHER, uuid } from '../support/conversation-screen';

const row = (n: number, text = `text ${n}`, over = {}) => new FlowMessage(message(uuid(n), text, over) as never);
const talk = (over: Partial<IConversation> = {}) =>
  new Conversation({ id: '33333333-3333-4333-8333-333333333333', title: 'A talk', ...over } as never);
const viewer = { selfIds: [ME], nameOf: (m: FlowMessage) => m.sender_name ?? '', entitiesOf: () => [] };

describe('what an app is sent', () => {
  it('500 messages at once, then only what moved', () => {
    const feed = new AppFeed();
    const messages = Array.from({ length: 500 }, (_, i) => row(i));
    const first = feed.next(talk(), messages, viewer)!;
    expect([first.reset, first.changed.length, first.removed]).toEqual([true, 500, []]);
    expect(feed.next(talk(), messages, viewer), 'nothing moved').toBeNull();
    messages[7].delivered_at = '2026-01-02T00:00:00Z';
    expect(feed.next(talk(), messages, viewer), 'a receipt is nothing to an app').toBeNull();
    messages[7].text = 'edited';
    const next = feed.next(talk(), [...messages.slice(1), row(900)], viewer)!;
    expect(next.reset).toBe(false);
    expect(next.changed.map((m) => m.id)).toEqual([uuid(7), uuid(900)]);
    expect(next.removed).toEqual([uuid(0)]);
    expect(feed.next(talk({ title: 'Renamed' }), [...messages.slice(1), row(900)], viewer)?.conversation.title).toBe('Renamed');
    feed.reset();
    expect(feed.next(talk(), messages, viewer)).toMatchObject({ reset: true, changed: { length: 500 } });
  });

  it('the message the person clicked, and nothing when it is gone: they are on the newest', () => {
    const feed = new AppFeed();
    const messages = [row(1), row(2), row(3)];
    const on = (selected?: string) => feed.next(talk(), messages, viewer, selected)?.current;
    expect(on()).toBe('');
    expect(on(uuid(1)), 'a click alone is news').toBe(uuid(1));
    expect(on(uuid(1)), 'the same one is not').toBeUndefined();
    expect(on(uuid(77)), 'one it does not have').toBe('');
  });

  it('named fields only: who, when and what, never the row', () => {
    const [mine, theirs] = new AppFeed().next(talk(), [row(1, 'hi', { sender_id: ME }), row(2)], viewer)!.changed;
    expect([mine.mine, theirs.mine, theirs.sender_name]).toEqual([true, false, 'Dana']);
    expect(Object.keys(mine).sort()).toEqual([
      'at', 'entities', 'files', 'id', 'kind', 'mark', 'mine', 'sender_id', 'sender_name', 'text', 'value',
    ]);
  });

  it('what a message carries is a value and its kind, a kind Flowpad never heard of too, and what the hub wrote', async () => {
    const it = { node_typeid: 'compute_node-1', state: 'done', send_id: 's1' };
    const rows = [
      row(1, 'a lead', { value: { spec_kind: 'acme.lead', name: 'Dana' } }), row(2, 'plain'), row(3, 'answer', { metadata: { it } }),
      row(4, 'request', { metadata: { it: { agent_id: 'a', op_id: 'disk', send_id: 's1' } } }),
      row(5, 'issue', { metadata: { issue: { issue_typeid: 'issue-1', title: 'No tokens' } } }),
    ];
    const read = new AppFeed().next(talk(), rows, viewer)!.changed.map((m) => m.value);
    expect(read.map((v) => v?.kind)).toEqual(['acme.lead', undefined, 'it.reply', 'it.request', 'monitoring.issue']);
    expect([read[0]?.value, read[2]?.value]).toEqual([{ name: 'Dana' }, it]);
    const asked = await runAction({ shipped: false, pressed: false }, { message: () => rows[0] } as never, 'message.value', { message: 'x' });
    expect(asked, 'the same, when it is asked for').toEqual(read[0]);
  });
});

describe('what an app may show', () => {
  const approve = { id: 'approve', label: 'Approve', icon_name: '', confirm: 'Approve this?', needs_text: false, destructive: false, when: 'open', done_mark: '' };
  const rules = { messages: new Set(['m1']), shipped: false, channelActions: [approve as never] };

  it.each([null, 'text', 5, [], undefined])('nothing usable in %s', (raw) => expect(readShown(raw, rules)).toBeNull());

  it('drops every part of the wrong shape and keeps the rest', () => {
    const shown = readShown(
      {
        toolbar: [{ id: 'ok', label: ' Go ' }, { id: 'ok', label: 'twice' }, { label: 'no id' }, 'x', { id: 'y', label: 7 }],
        actions: { m1: [{ id: 'a', label: 'A' }], unknown: [{ id: 'b', label: 'B' }] },
        panel: { title: 'x'.repeat(200), badge: 'many' },
        fold: ['m1', 'm1', 'unknown', 3],
      },
      rules,
    )!;
    expect(shown.toolbar!.map((a) => [a.id, a.label])).toEqual([['ok', 'Go']]);
    expect(Object.keys(shown.actions)).toEqual(['m1']);
    expect([shown.panel?.title.length, shown.panel?.badge, shown.fold]).toEqual([40, undefined, ['m1']]);
    expect(readShown({ toolbar: Array.from({ length: 50 }, (_, i) => ({ id: `${i}`, label: 'x' })) }, rules)!.toolbar!.length).toBe(8);
  });

  it('offers a full page only when the app says so, and draws a button whose work is done', () => {
    expect([readShown({}, rules)!.page, readShown({ page: 'yes' }, rules)!.page, readShown({ page: true }, rules)!.page]).toEqual([false, false, true]);
    const tone = (value: unknown) => readShown({ toolbar: [{ id: 'a', label: 'A', tone: value }] }, rules)!.toolbar![0].tone;
    expect([tone('good'), tone('red'), tone({}), tone(undefined)]).toEqual(['good', undefined, undefined, undefined]);
    const done = (value: unknown) => readShown({ actions: { m1: [{ id: 'r', label: 'Resolve', done: value }] } }, rules)!.actions.m1.buttons[0].done;
    expect(done({ label: 'Resolved', at: '2026-01-02T00:00:00Z' })).toEqual({ label: 'Resolved', at: '2026-01-02T00:00:00Z' });
    expect(done({ label: 'Resolved', at: 'yesterday' })).toEqual({ label: 'Resolved', at: undefined });
    expect([done(true), done({ at: '2026-01-02' }), done(undefined)]).toEqual([undefined, undefined, undefined]);
  });

  it('leaves the toolbar to the channel unless it names one, and has no tab without a title', () => {
    expect(readShown({}, rules)).toMatchObject({ toolbar: undefined, panel: null });
    expect(readShown({ toolbar: [], panel: { badge: 3 } }, rules)).toMatchObject({ toolbar: [], panel: null });
  });

  it('takes a list as short for buttons, and gives a view to the newest few that ask for one', () => {
    const said = (value: unknown) => readShown({ actions: { m1: value }, toolbar: value }, rules)!;
    const [short, long] = [said([{ id: 'a', label: 'A' }]), said({ buttons: [{ id: 'a', label: 'A' }], view: 'yes' })];
    expect([short.actions, short.toolbar]).toEqual([long.actions, long.toolbar]);
    expect(said({ view: true }).actions).toEqual({ m1: { buttons: [], view: true } });
    expect([said({}), said({ buttons: 'x' }), said(7)].map((shown) => shown.actions)).toEqual([{}, {}, {}]);
    const many = Array.from({ length: 9 }, (_, i) => `m${i}`);
    const under = readShown(
      { actions: Object.fromEntries([...many].reverse().map((id) => [id, { view: true, buttons: id === 'm0' ? [{ id: 'a', label: 'A' }] : [] }])) },
      { ...rules, messages: new Set(many) },
    )!.actions;
    expect(Object.keys(under), 'one with a button keeps it').toEqual(['m0', 'm4', 'm5', 'm6', 'm7', 'm8']);
    expect(under.m0.view).toBe(false);
  });

  it("draws a channel's verb as the channel says it, and refuses any other act to an app that is not shipped", () => {
    const asks = (act: unknown): AppAction[] =>
      readShown({ toolbar: [{ id: 'more', label: 'Read more', act }] }, rules)!.toolbar!;
    expect(asks({ name: 'channel.act', args: { action: 'approve' } })[0]).toMatchObject({ label: 'Approve', confirm: 'Approve this?' });
    expect(asks({ name: 'channel.act', args: { action: 'merge' } })).toEqual([]);
    expect(asks({ name: 'issue.fix' })).toEqual([]);
    expect(asks({ name: 'message.show' })[0].label, 'what any app may do').toBe('Read more');
    const under = { m1: [{ id: 'more', label: 'Go', act: { name: 'channel.act', args: { action: 'approve' } } }] };
    expect(readShown({ actions: under }, rules)!.actions, 'a verb of the whole conversation, under one message').toEqual({});
    expect(readShown({ toolbar: [{ id: 'f', label: 'Fix', act: { name: 'issue.fix' } }] }, { ...rules, shipped: true })!.toolbar!.length).toBe(1);
  });
});

describe('what an app may put in the notice of an arrival', () => {
  const rules = { messages: new Set(['m1']), shipped: false, channelActions: [{ id: 'merge', label: 'Merge', confirm: 'Merge it?' }] as never };
  const said = (notification: unknown, over = {}) => readShown({ notification }, { ...rules, ...over })!.notification;
  it('a line, buttons, a view, or nothing at all', () => {
    expect([undefined, null, 'text', {}, { text: '  ', buttons: 'x', view: 'yes' }].map((one) => said(one))).toEqual([null, null, null, null, null]);
    expect(said({ text: `${'x'.repeat(400)}`, view: true })).toEqual({ text: 'x'.repeat(300), buttons: [], view: true });
  });
  it('with the limits of its toolbar: the verbs of its channel as declared, and nothing only Flowpad does', () => {
    const buttons = [
      { id: 'yes', label: 'Yes', act: { name: 'page_access.decide', args: { decision: 'approve' } } },
      { id: 'more', label: 'Read more', act: { name: 'channel.act', args: { action: 'merge' } } },
      { id: 'own', label: 'Later' },
    ];
    expect(said({ buttons })!.buttons.map((b) => [b.id, b.label, b.confirm])).toEqual([['more', 'Merge', 'Merge it?'], ['own', 'Later', '']]);
    expect(said({ buttons }, { shipped: true })!.buttons.map((b) => b.id)).toEqual(['yes', 'more', 'own']);
  });
});

it('what is offered is one rule wherever it is drawn: open or ended, and done once we marked it', () => {
  const buttons = [{ id: 'approve', label: 'Approve', done_mark: 'approved' }, { id: 'reopen', label: 'Reopen', when: 'ended' }, { id: 'web', label: 'Open', when: 'any' }] as AppAction[];
  const marked = row(1, 'yes', { mark: { key: 'approved', label: 'Approved' }, sender_id: ME });
  const at = (ended: boolean, messages: FlowMessage[]) => offered(buttons, ended, messages, [ME]).map((b) => [b.id, b.done?.label]);
  expect(at(false, [])).toEqual([['approve', undefined], ['web', undefined]]);
  expect(at(false, [marked])).toEqual([['approve', 'Approved'], ['web', undefined]]);
  expect(at(true, [marked])).toEqual([['reopen', undefined], ['web', undefined]]);
});

describe('what may be folded', () => {
  const never = () => false;
  it('what others wrote, and a diagnosis this computer wrote', () => {
    expect(mayFold(row(1), [ME], never)).toBe(true);
    expect(mayFold(row(1, 'x', { sender_id: ME, kind: 'diagnosis' }), [ME], never)).toBe(true);
  });
  it.each([
    ['my own', { sender_id: ME }],
    ['an agent of mine', { sender_id: `agent:${OTHER}` }],
    ['an invitation', { kind: 'invitation' }],
    ['a sealed value', { kind: 'sealed_note' }],
    ['a kind this build does not know', { kind: 'new_kind' }],
    ['a draft', { delivery_status: 'draft' }],
    ['a prompt to approve', { attachment: [{ attachment_type: 'prompt', data: 'x' }] }],
    ['a prompt it carries', { attachment: [{ attachment_type: 'type_id', data: `prompt-${OTHER}` }] }],
    ['an app', { attachment: [{ attachment_type: 'file', data: 'files/app.html' }] }],
  ])('never %s', (_, over) => {
    expect(mayFold(row(1, 'x', over), [ME], never)).toBe(false);
  });
  it('never what waits for an answer', () => expect(mayFold(row(1), [ME], (id) => id === uuid(1))).toBe(false));

  it('neighbours are one line, in place', () => {
    const items = ['a', 'b', 'C', 'd', 'E', 'f', 'g'].map((key) => ({ key }));
    const feed = foldFeed(items, ({ key }) => key === key.toLowerCase());
    expect(feed.map((x) => (isFoldedRun(x) ? x.folded.map((i) => i.key).join('') : x.key))).toEqual(['ab', 'C', 'd', 'E', 'fg']);
  });
});

describe('which app a conversation is shown through', () => {
  const chosen = `micro_app-${OTHER}`;
  const needed = `micro_app-${uuid(70)}`;
  const channels = `micro_app-${uuid(71)}`;
  /** The app is in one of the conversation's two context lists, marked or not. */
  const has = (list: 'private' | 'shared', data: Record<string, unknown> = {}) =>
    talk({ [`${list}_context_entities`]: [chosen], [`${list}_context_entity_data`]: { [chosen]: data } } as never);
  afterEach(() => void delete SHIPPED_APPS.fake);

  it('the channel says, then what this computer chose, then what the conversation needs once it is here', () => {
    SHIPPED_APPS.fake = () => Promise.resolve('');
    const conversation = talk();
    conversation.required_app = { typeid: `micro_app-${uuid(72)}`, name: 'board', local: '' };
    expect(activeAppOf(conversation), 'not here: a plain conversation').toBeNull();
    conversation.required_app = { ...conversation.required_app, local: needed };
    expect(String(activeAppOf(conversation)?.webApp)).toBe(needed);
    const own = has('private', { role: 'app' });
    own.required_app = conversation.required_app;
    expect(String(activeAppOf(own)?.webApp)).toBe(chosen);
    const channel = vi.spyOn(own, 'channel_spec', 'get').mockReturnValue({ app: channels } as never);
    expect(String(activeAppOf(own)?.webApp), 'the web app the channel comes with').toBe(channels);
    channel.mockReturnValue({ app: 'fake' } as never);
    expect(activeAppOf(own)).toEqual({ key: 'fake', webApp: null });
  });
  it('none for a plain conversation, and never one that was only shared into it', () => {
    expect(activeAppOf(talk())).toBeNull();
    expect(activeAppOf(has('private'))).toBeNull();
    expect(activeAppOf(has('shared', { role: 'app' })), 'even marked').toBeNull();
  });
});

describe('what an app may do', () => {
  const act = vi.fn(() => Promise.resolve());
  const context = { conversation: { act }, message: () => row(1), showMessage: vi.fn() } as unknown as ActionContext;

  it('a verb of the channel only on a press', async () => {
    await expect(runAction({ shipped: true, pressed: false }, context, 'channel.act', { action: 'approve' })).rejects.toThrow('may not');
    expect(act).not.toHaveBeenCalled();
    await runAction({ shipped: false, pressed: true }, context, 'channel.act', { action: 'approve', text: 'ok' });
    expect(act).toHaveBeenCalledWith('approve', 'ok');
  });
  it.each(['nope', 'constructor', '__proto__'])('nothing by the name %s', async (name) => {
    await expect(runAction({ shipped: true, pressed: true }, context, name)).rejects.toThrow('may not');
  });
});
