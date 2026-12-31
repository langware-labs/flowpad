/**
 * A tag's automations beside the form of a new one: what each does, one opened by a click (the address, nothing
 * else), and every form as it was left while the person goes from one to another.
 */
import { i18n } from '@lingui/core';
import { I18nProvider } from '@lingui/react';
import { Agent, PROMPT_WORKER, Trigger, type AutomationSummary } from '@sdk';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import '@src/i18n-init';

const nav = vi.hoisted(() => ({ openDock: vi.fn() }));
const dock = vi.hoisted(() => ({ current: null as null | { options?: Record<string, string> } }));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: nav, currentDock: dock.current }),
  useCurrentDock: () => dock.current,
}));
vi.mock('@src/hooks/useContext', () => ({ useContext: () => ({ project: { id: 'p1' } }) }));
vi.mock('@src/components/stream-inbox-view/AttachedChannelsBar', () => ({ useAttachedChannels: () => ({ rows: [] }) }));
vi.mock('@src/notifications', () => ({ notify: { success: vi.fn(), error: vi.fn() } }));
vi.mock('@src/hooks/entity-hooks', () => ({
  useEntitiesQuery: () => ({ data: [{ id: 'ds-1', name: 'Telegram' }] }),
  useEntity: () => ({ data: null }),
}));
vi.mock('@src/components/tags/MessageTags', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@src/components/tags/MessageTags')>()),
  useTagDefinitions: () => [],
  useTagColors: () => new Map(),
}));

import { AutomationsView } from '@src/components/automations/AutomationsView';

const FROM = { message: 'c82a1115-2f20-42e0-aa2a-4658898b5873', conversation: 'c1', back: '/dock/stream_inbox' };
const NEW = { creating: 'message', tag: 'sales.boardy', ...FROM };
const [OFF, DIGEST, REPLY, OTHER] = ['rule-1', 'rule-2', 'rule-3', 'rule-4'];
const row = (id: string, tag: string, then: object[], patch: object = {}, event: object = {}) =>
  ({ id, name: id, enabled: true, last_runs: [], then, ...patch,
    when: { kind: 'event', text: '', event: { pattern: 'stream_inbox.*.message.projected', title: '', description: '', message_tags: [tag], ...event } } }) as unknown as AutomationSummary;
const ROWS = [
  row(OFF, 'sales.boardy', [{ kind: 'mark_read', text: '' }], { enabled: false }),
  row(DIGEST, 'sales.boardy', [{ kind: 'mark_read', text: '' }, { kind: 'archive', text: '' }],
    { last_runs: [{ id: 'r', ts: new Date(Date.now() - 2 * 3600_000).toISOString(), status: 'succeeded' }] },
    { condition: 'it is the digest', channels: ['data_source:ds-1'] }),
  row(REPLY, 'sales', [{ kind: 'run_agent', text: '', target: PROMPT_WORKER, prompt: 'Draft a reply' }]),
  row(OTHER, 'billing', [{ kind: 'archive', text: '' }]),
];

let client: QueryClient;
const ui = () => <I18nProvider i18n={i18n}><QueryClientProvider client={client}><AutomationsView /></QueryClientProvider></I18nProvider>;
let view: ReturnType<typeof render>;
/** Goes where the last click asked to. */
const follow = () => {
  dock.current = nav.openDock.mock.lastCall![0];
  view.rerender(ui());
};
const list = () => screen.findByTestId('message-rule-tag-automations');
const open = async (id: string) => {
  fireEvent.click(within(await list()).getByTestId(`tag-automation-${id}`));
  follow();
};
const addStep = async (kind: string) => {
  fireEvent.click(await screen.findByTestId('rule-step-add'));
  fireEvent.click(screen.getByTestId(`rule-step-kind-${kind}`));
};
const stepKinds = () => screen.queryAllByTestId(/^rule-step-\d+$/).map((step) => step.getAttribute('data-kind'));

beforeEach(() => {
  client = new QueryClient({ defaultOptions: { queries: { retry: false }, mutations: { retry: false } } });
  nav.openDock.mockReset();
  vi.spyOn(Trigger, 'overview').mockResolvedValue({ rows: ROWS, warnings: [] } as never);
  vi.spyOn(Trigger, 'check').mockResolvedValue({ findings: [] } as never);
  vi.spyOn(Agent, 'runnableHere').mockResolvedValue([]);
  vi.spyOn(Trigger, 'load').mockImplementation((id) => Promise.resolve({
    id, name: id, trigger_type: 'tag', tag_pattern: 'stream_inbox.*.message.projected', message_tags: ['sales.boardy'],
    then: { steps: [{ id: 'a', ref: 'archive-conversation' }] }, enabled: true, isMessageRule: true,
  } as unknown as Trigger));
  dock.current = { options: NEW };
  view = render(ui());
});
afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

it('lists what the tag has, its parent included, and a click only goes to that automation', async () => {
  const card = await list();
  expect(within(card).getAllByRole('listitem').map((item) => item.textContent)).toEqual([
    'mark it as read, archive the conversationOnly if it is the digest · Telegram2h ago', 'Draft a replysales', 'mark it as readOff',
  ]);
  expect(screen.queryByTestId('tag-automation-new')).toBeNull();
  await open(DIGEST);
  expect(dock.current!.options).toEqual({ ...NEW, trigger: DIGEST });
  await waitFor(() => expect(stepKinds()).toEqual(['archive']));
  expect(screen.getByTestId(`tag-automation-${DIGEST}`).getAttribute('aria-current')).toBe('true');
});

it('keeps every form as it was left', async () => {
  await addStep('archive');
  await open(DIGEST);
  await addStep('mark_read');
  await open(REPLY);
  expect((await screen.findByTestId(`tag-automation-${DIGEST}`)).textContent).toContain('Not saved');
  fireEvent.click(screen.getByTestId('tag-automation-new'));
  follow();
  expect(dock.current!.options).toEqual(NEW);
  expect(stepKinds()).toEqual(['archive']);
  await open(DIGEST);
  expect(stepKinds()).toEqual(['archive', 'mark_read']);
});

it('starts the next new automation empty once this one is saved', async () => {
  vi.spyOn(Trigger, 'createAutomation').mockResolvedValue({ id: 'rule-5' } as Trigger);
  await list();
  await addStep('archive');
  fireEvent.click(screen.getByTestId('automation-save'));
  await waitFor(() => expect(nav.openDock).toHaveBeenCalledTimes(2)); // the saved one, then back to the message
  await open(DIGEST);
  dock.current = { options: NEW };
  view.rerender(ui());
  await waitFor(() => expect(screen.getByTestId('message-rule-page').getAttribute('data-automation-id')).toBe('new'));
  expect(stepKinds()).toEqual([]);
});

it('says nothing on an automation that is the only one on its tag', async () => {
  await list();
  dock.current = { options: { trigger: OTHER } };
  vi.spyOn(Trigger, 'load').mockResolvedValue({ id: OTHER, message_tags: ['billing'], then: null, isMessageRule: true } as unknown as Trigger);
  view.rerender(ui());
  await waitFor(() => expect(screen.getByTestId('message-rule-page').getAttribute('data-automation-id')).toBe(OTHER));
  expect(screen.queryByTestId('message-rule-tag-automations')).toBeNull();
});
