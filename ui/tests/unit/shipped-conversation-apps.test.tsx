/** The apps Flowpad ships, each run from its own file: the rules every app follows, then what is only its own. */
import { cleanup, waitFor } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { SHIPPED_APPS } from '@src/components/conversation-app/shipped';
import { shippedWords } from '@src/components/conversation-app/shipped-words';
import type { Widget } from '@src/components/conversation-app/shown';
import { conformsAsConversationApp, openApp, type AppUnderTest } from '../support/conversation-app-kit';
import { ME, message, OTHER, uuid } from '../support/conversation-screen';
import { bringIntoView } from '../support/locked-app';
import { APP_ACCESS, askedPage, AUTOMATIONS, CONVERSATION_TYPES, DIAGNOSIS, DIAGNOSIS_STATE, IT, MONITORING, PULL_REQUEST, type ConversationType } from '../support/conversation-types';

const files = Object.fromEntries(
  await Promise.all(Object.entries(SHIPPED_APPS).map(async ([name, load]) => [name, await load()] as const)),
);
const underTest = ({ app, conversation, answers = {} }: ConversationType, over: Record<string, unknown> = {}): AppUnderTest => ({
  html: files[app],
  conversation,
  onCall: (name) => Promise.resolve({ ...answers, ...over }[name] ?? null),
});
const labels = (widget?: Widget) => widget?.buttons.map((a) => a.label);

describe('the files of the shipped apps', () => {
  it('say only words that have a translation, and none is translated for nothing', () => {
    const said = Object.values(files).flatMap((html) => [...html.matchAll(/\bt\('([^']+)'/g)].map((m) => m[1]));
    expect([...new Set(said)].sort()).toEqual(Object.keys(shippedWords()).sort());
    // In English a word is what the file says, its `{name}`s included.
    for (const [english, word] of Object.entries(shippedWords())) expect(word).toBe(english);
  });
  it('never write what they were given as HTML', () => {
    for (const html of Object.values(files)) expect(html).not.toMatch(/innerHTML|outerHTML|insertAdjacentHTML|document\.write/);
  });
});

for (const type of Object.values(CONVERSATION_TYPES)) conformsAsConversationApp(type.app, underTest(type), type.messages);

describe('Automations', () => {
  it('has the latest result beside the chat, and the earlier ones under it', async () => {
    const earlier = message(uuid(100), 'You used 1M tokens', { kind: 'automation_result', sent_at: '2025-12-31T09:00:00Z' });
    const app = await openApp(underTest(AUTOMATIONS), [earlier, ...AUTOMATIONS.messages()]);
    await waitFor(() => expect(app.page.body.textContent).toContain('14 today'));
    expect([...app.page.querySelectorAll('.line')]).toHaveLength(1);
    expect(app.calls.filter((c) => c.name === 'automation.state'), 'one question for all of them').toHaveLength(1);
    expect(app.shown().actions).toEqual({ [uuid(101)]: { buttons: [expect.objectContaining({ label: 'Ask about this' })], view: false } });
  });
  it('goes back to the session a result was already asked about in', async () => {
    const app = await openApp(underTest(AUTOMATIONS, { 'automation.state': { asked: [`spec-${uuid(92)}`] } }), AUTOMATIONS.messages());
    await waitFor(() => expect(labels(app.shown().actions[uuid(101)])).toEqual(['Back to the session']));
  });
});

describe('Decisions', () => {
  const marked = (n: number, key: string, tone: string) => message(uuid(n), key, { mark: { key, label: key, tone } });
  it('has what each person decided last, and leaves the buttons to the channel', async () => {
    const app = await openApp(underTest(PULL_REQUEST), [marked(210, 'Changes requested', 'negative'), marked(211, 'Approved', 'positive')]);
    expect(app.page.body.textContent).toContain('Approved');
    expect(app.page.body.textContent).not.toContain('Changes requested');
    expect(app.shown().toolbar).toBeUndefined();
  });
  it('has no panel while nobody decided', async () => {
    expect((await openApp(underTest(PULL_REQUEST), [message(uuid(212), 'Please review')])).shown().panel).toBeNull();
  });
});

describe('Monitoring', () => {
  it('moves an issue when Flowpad did what the button says, and until the hub says otherwise', async () => {
    const app = await openApp(underTest(MONITORING), MONITORING.messages());
    expect(labels(app.shown().actions[uuid(401)])).toEqual(['Refill', 'Mark in progress', 'Close']);
    app.press({ id: 'close', messageId: uuid(401) });
    await waitFor(() => expect(labels(app.shown().actions[uuid(401)])).toEqual(['Reopen']));
    expect(app.shown().panel).toEqual({ title: 'Issues', badge: undefined });
  });
});

describe('App access', () => {
  const table = (page: Document) =>
    [...page.querySelectorAll('tbody tr')].map((tr) => [
      tr.querySelector('strong')?.textContent, tr.querySelector('.chip')?.textContent, tr.querySelector('.chip + .small')?.textContent,
      [...tr.querySelectorAll('button')].map((b) => b.textContent).join(),
    ]);
  const buttonOf = (page: Document, does: string) => page.querySelector<HTMLButtonElement>(`[data-does="${does}"]`)!;

  it('has the waiting page first, and buttons only on what the server still holds', async () => {
    const app = await openApp(underTest(APP_ACCESS), APP_ACCESS.messages());
    expect(table(app.page)).toEqual([
      ['localhost:5172', 'Waiting for you', undefined, 'Approve,Reject'],
      ['localhost:5171', 'Has access', 'Until Flowpad restarts', 'Remove access'],
      ['localhost:5174', 'No access', 'Flowpad restarted', ''],
      ['localhost:5173', 'No access', 'You rejected it', ''],
    ]);
    expect(app.page.body.textContent).toContain('35 times');
    expect(app.shown().panel).toEqual({ title: 'Pages', badge: 1 });
  });
  it('puts both answers in the notice of the page that asked, and for one that waits no more what it has', async () => {
    const at = (row: number) => openApp(underTest(APP_ACCESS), [APP_ACCESS.messages()[row]]).then((app) => app.shown().notification);
    const rows = APP_ACCESS.messages().map((row) => (row.value as { origin: string }).origin);
    const waits = (await at(rows.indexOf('http://localhost:5172')))!;
    expect(waits.buttons.map((b) => [b.label, b.tone, b.act])).toEqual([
      ['Approve', 'good', { name: 'page_access.decide', args: { request: uuid(982), decision: 'approve' } }],
      ['Reject', 'bad', { name: 'page_access.decide', args: { request: uuid(982), decision: 'reject' } }],
    ]);
    cleanup();
    expect(await at(rows.indexOf('http://localhost:5171'))).toEqual({ text: 'Has access · Until Flowpad restarts', buttons: [], view: false });
  });
  it('lists a page whose message was deleted: it may still have access', async () => {
    const app = await openApp(underTest(APP_ACCESS), APP_ACCESS.messages().slice(3));
    expect(table(app.page).map(([page]) => page)).toContain('localhost:5171');
  });
  it('names the app a yes was given to, says how long it lasts, and what took its place', async () => {
    const app = { app: 'Sales Desk' };
    const held = [
      askedPage(1, 'ended'),
      askedPage(2, 'approved', { ...app, id: uuid(990), origin: 'http://localhost:5171', path: '', lasts: 'removed' }),
      askedPage(3, 'approved', { app: 'Usage', origin: '', path: '/Users/me/usage.html', lasts: 'change' }),
      askedPage(4, 'open', { folder: '~/dev/desk/ui', lasts: 'removed' }),
    ];
    const { page } = await openApp(underTest(APP_ACCESS, { 'page_access.state': held }), []);
    expect(table(page).sort()).toEqual([
      ['Sales Desk', 'Has access', 'Until you remove it', 'Remove access'],
      ['Usage', 'Has access', 'Until its file changes', 'Remove access'],
      ['localhost:5171', 'No access', 'Another program runs there now', ''],
      ['localhost:5174', 'Waiting for you', undefined, 'Approve,Reject'],
    ]);
    expect(page.body.textContent, 'what a yes is given to is said before it').toContain('Remembered for desk/ui until you remove it.');
    expect([...page.querySelectorAll('td code')].map((at) => at.textContent).sort()).toEqual(['/Users/me/usage.html', 'desk/ui', 'localhost:5171']);
  });
  it('offers nothing in a window that may not answer, and says where to', async () => {
    const app = await openApp(underTest(APP_ACCESS, { 'page_access.state': null }), [
      message(uuid(720), 'asks', { value: { spec_kind: 'page.access_request', ...askedPage(2, 'open', { closes_at: '2999-01-01T00:00:00Z' }) } }),
    ]);
    expect(table(app.page)).toEqual([['localhost:5172', 'Waiting for you', undefined, '']]);
    expect(app.page.body.textContent).toContain('Answer this in Flowpad itself.');
  });
  it('takes no Approve until its whole row was in view for a second; Reject waits for nothing', async () => {
    const app = await openApp(underTest(APP_ACCESS), APP_ACCESS.messages());
    const held: (() => void)[] = [];
    const realm = app.page.defaultView as unknown as { setTimeout: unknown };
    realm.setTimeout = (run: (...args: unknown[]) => void, ms: number, ...args: unknown[]) => {
      if (ms === 1000) held.push(() => run(...args));
      return held.length;
    };
    expect([buttonOf(app.page, 'approve').disabled, buttonOf(app.page, 'reject').disabled]).toEqual([true, false]);
    bringIntoView(app.page, 0.5);
    expect(held, 'half of it is not the request').toHaveLength(0);
    bringIntoView(app.page);
    expect(buttonOf(app.page, 'approve').disabled).toBe(true);
    held[0]();
    expect(buttonOf(app.page, 'approve').disabled).toBe(false);
    buttonOf(app.page, 'approve').click();
    await waitFor(() => expect(app.calls.map((c) => c.args)).toContainEqual({ request: uuid(982), decision: 'approve' }));
    await waitFor(() => expect(buttonOf(app.page, 'approve').disabled, 'drawn again, it is read again').toBe(true));
  });
});

describe('Diagnosis', () => {
  it('shares what the person did not leave out', async () => {
    const app = await openApp(underTest(DIAGNOSIS), DIAGNOSIS.messages());
    const share = () => app.shown().actions[uuid(501)]?.buttons.find((a) => a.id === 'share')?.act;
    await waitFor(() => expect(share()?.args).toEqual({ left_out: [] }));
    app.page.querySelector<HTMLInputElement>('input[type=checkbox]')!.click();
    await waitFor(() => expect(share()?.args).toEqual({ left_out: ['server.log'] }));
  });
  it('offers nothing on a request another person wrote, and says nothing before there is one', async () => {
    const theirs = DIAGNOSIS.messages().map((m) => ({ ...m, sender_id: OTHER }));
    const app = await openApp(underTest(DIAGNOSIS), theirs);
    await waitFor(() => expect(app.shown().panel?.title).toBe('Diagnosis'));
    expect(app.shown().actions).toEqual({});
    app.hears([message(uuid(510), 'Hi', { sender_id: ME })]);
    await waitFor(() => expect(app.shown().panel).toBeNull());
  });
  const said = async (state: object) => {
    const app = await openApp(underTest(DIAGNOSIS, { 'help.state': { ...DIAGNOSIS_STATE, ...state } }), DIAGNOSIS.messages());
    await waitFor(() => expect(app.page.body.textContent).toContain('Issue'));
    return { text: app.page.body.textContent, offered: labels(app.shown().actions[uuid(501)]) };
  };
  it('says where it stands, and offers only what applies there', async () => {
    const asked = await said({ state: 'help_requested', reported: true });
    expect(asked.text, 'the task bar says it from here on').not.toContain('Status');
    expect(asked.offered).toEqual(['Share', 'Done']);
    cleanup();
    const noLocalFix = await said({ diagnosis: { ...DIAGNOSIS_STATE.diagnosis, local_fix: false } });
    expect(noLocalFix.offered).toEqual(['Ask for help', 'Share', 'Done']);
    cleanup();
    const none = await said({ availability: 'failed', diagnosis: null });
    expect(none.text).toContain('Could not run');
    expect(none.text).not.toContain('Root cause');
    cleanup();
    expect((await said({ diagnosis: null, finding: 'This is a Flowpad bug' })).text).toContain('This is a Flowpad bug');
  });
  it("reads it again when the diagnosis's file lands", async () => {
    const [request] = DIAGNOSIS.messages();
    const carries = (here: boolean) => {
      const file = { attachment_type: 'file', data: 'data/diagnosis.value.json' };
      return [{ ...request, attachment: [file], body_downloaded: true, body_missing_attachments: here ? [] : [file] }];
    };
    const app = await openApp(underTest(DIAGNOSIS), carries(false));
    const reads = () => app.calls.filter((c) => c.name === 'help.state').length;
    await waitFor(() => expect(reads()).toBe(1));
    app.hears(carries(true));
    await waitFor(() => expect(reads()).toBe(2));
  });
  it('takes no press while it runs', async () => {
    const app = await openApp(underTest(DIAGNOSIS, { 'help.state': { ...DIAGNOSIS_STATE, state: 'fixing' } }), DIAGNOSIS.messages());
    await waitFor(() => expect(labels(app.shown().actions[uuid(501)])).toEqual(['Share']));
  });
});

describe('IT', () => {
  it('keeps an answer of anyone but the agent that was asked out of the request', async () => {
    const [ask, , off] = IT.messages();
    const app = await openApp(underTest(IT), [ask, { ...off, sender_id: OTHER }]);
    expect(app.shown().fold).toEqual([]);
    expect(app.shown().actions[uuid(601)]).toBeUndefined();
  });
  it('shows a machine once, by its latest answer', async () => {
    const [ask, , off] = IT.messages();
    const ran = message(uuid(620), '12 GB free', { sender_id: off.sender_id, metadata: { it: { ...(off.metadata as { it: object }).it, state: 'done' } } });
    const app = await openApp(underTest(IT), [ask, off, ran]);
    expect(app.page.querySelectorAll('[data-machine]')).toHaveLength(1);
    expect(app.page.body.textContent).toContain('12 GB free');
    expect(app.shown().fold).toEqual([uuid(612), uuid(620)]);
  });
});
