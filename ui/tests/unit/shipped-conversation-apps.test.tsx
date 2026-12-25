/** The apps Flowpad ships, each run from its own file: the rules every app follows, then what is only its own. */
import { waitFor } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { SHIPPED_APPS } from '@src/components/conversation-app/shipped';
import { shippedWords } from '@src/components/conversation-app/shipped-words';
import { conformsAsConversationApp, openApp, type AppUnderTest } from '../support/conversation-app-kit';
import { ME, message, OTHER, uuid } from '../support/conversation-screen';
import { AUTOMATIONS, CONVERSATION_TYPES, DIAGNOSIS, DIAGNOSIS_STATE, IT, MONITORING, PULL_REQUEST, type ConversationType } from '../support/conversation-types';

const files = Object.fromEntries(
  await Promise.all(Object.entries(SHIPPED_APPS).map(async ([name, app]) => [name, await app.load()] as const)),
);
const underTest = ({ app, conversation, answers = {} }: ConversationType, over: Record<string, unknown> = {}): AppUnderTest => ({
  html: files[app],
  conversation,
  onCall: (name) => Promise.resolve({ ...answers, ...over }[name] ?? null),
});
const labels = (actions?: { label: string }[]) => actions?.map((a) => a.label);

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
    expect(app.shown().actions).toEqual({ [uuid(101)]: [expect.objectContaining({ label: 'Ask about this' })] });
  });
  it('goes back to the session a result was already asked about in', async () => {
    const app = await openApp(underTest(AUTOMATIONS, { 'automation.state': { asked: true } }), AUTOMATIONS.messages());
    await waitFor(() => expect(labels(app.shown().actions?.[uuid(101)])).toEqual(['Back to the session']));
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
    expect(labels(app.shown().actions?.[uuid(401)])).toEqual(['Refill', 'Mark in progress', 'Close']);
    app.press({ id: 'close', messageId: uuid(401) });
    await waitFor(() => expect(labels(app.shown().actions?.[uuid(401)])).toEqual(['Reopen']));
    expect(app.shown().panel).toEqual({ title: 'Issues', badge: undefined });
  });
});

describe('Diagnosis', () => {
  it('shares what the person did not leave out', async () => {
    const app = await openApp(underTest(DIAGNOSIS), DIAGNOSIS.messages());
    const share = () => app.shown().actions?.[uuid(501)]?.find((a) => a.id === 'share')?.act;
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
  it('takes no press while it runs', async () => {
    const app = await openApp(underTest(DIAGNOSIS, { 'help.state': { ...DIAGNOSIS_STATE, state: 'fixing' } }), DIAGNOSIS.messages());
    await waitFor(() => expect(labels(app.shown().actions?.[uuid(501)])).toEqual(['Share']));
  });
});

describe('IT', () => {
  it('keeps an answer of anyone but the agent that was asked out of the request', async () => {
    const [ask, , off] = IT.messages();
    const app = await openApp(underTest(IT), [ask, { ...off, sender_id: OTHER }]);
    expect(app.shown().fold).toEqual([]);
    expect(app.shown().actions?.[uuid(601)]).toBeUndefined();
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
