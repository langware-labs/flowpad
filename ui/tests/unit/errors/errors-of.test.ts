/**
 * What does not work, worked out from what the app knows (`docs/errors.md`): one error per cause, wherever it shows, with
 * the fix a person has. Each case is a state the backend really reports.
 */
import { describe, expect, it } from 'vitest';
import {
  type AutomationSummary,
  ConnectionKind,
  ConnectionState,
  type DataDriver,
  NeedsYouMark,
  type UserWarning,
} from '@sdk';
import { errorAt, placeOf } from '@src/components/errors/app-error';
import { errorsOf, heldFor, type Known, problemOf, type SignIn } from '@src/components/errors/errors-of';
import { fakeSource } from '../fake-source';

const NOW = new Date('2026-12-31T12:00:00Z');
const ago = (hours: number) => new Date(+NOW - hours * 3_600_000).toISOString();
const USER = '22222222-2222-4222-8222-222222222222';

const know = (over: Partial<Known>) =>
  errorsOf({
    sources: [],
    specFor: () => undefined,
    connections: [],
    automations: [],
    alerts: [],
    warnings: [],
    marks: new Map(),
    userId: USER,
    now: NOW,
    ...over,
  });
const put = (target: string, basis: string, at = ago(1)) =>
  new Map([[target, new NeedsYouMark({ target, basis, updated_date: at } as never)]]);

type Fields = Parameters<typeof fakeSource>[2];
const refused = {
  kind: 'connection',
  name: 'acme',
  title: 'Acme',
  state: 'refused',
  group: 'calendar',
  scopes: ['events'],
};
const signedOut: Fields = {
  status: 'setup',
  health: 'config_error',
  setup_needs: [refused],
  last_synced_at: ago(14),
  last_attempted_at: ago(1),
};
const held = {
  item_id: 'item-1',
  series: 'series-1',
  answer: 'accepted',
  title: 'Positioning',
  at: ago(2),
  detail: 'HTTP 401',
  sends_itself: true,
};
const calendar = (fields: Fields = {}) =>
  fakeSource('Calendar', 'acme_calendar', { ...signedOut, held_answers: [held], ...fields });
const account: SignIn = {
  kind: ConnectionKind.OAuth,
  provider: 'acme',
  group: 'calendar',
  account_key: 'noa',
  identity: 'noa@acme.test',
  display_name: 'Acme',
  state: ConnectionState.Connected,
};
const automation = (over: Record<string, unknown> = {}, run: Record<string, unknown> | null = {}) =>
  ({
    id: 'briefing',
    name: 'Morning briefing',
    group: 'mine',
    enabled: true,
    then: [],
    last_run: run && { ts: ago(1), status: 'failed', error: 'boom', data_driver: '', ...run },
    ...over,
  }) as unknown as AutomationSummary;

describe('one cause is one error, in every place it shows', () => {
  const source = calendar();
  const [error, ...rest] = know({
    sources: [source],
    connections: [account],
    automations: [automation({}, { data_driver: 'acme_calendar' })],
  });

  it('a sign-in that ran out: the source, its connection, the answer and the automation that wait for it', () => {
    expect(rest).toEqual([]);
    expect(error.places).toEqual({
      [placeOf.source(source.id)]: 'Signed out',
      [placeOf.signIn('acme', 'calendar', 'noa')]: 'Signed out',
      [placeOf.answer(source.id, 'series-1')]: 'Yes not sent',
      [placeOf.automation('briefing')]: 'Failed',
    });
    expect(error).toMatchObject({
      tone: 'red',
      title: 'Calendar is signed out',
      account: 'noa@acme.test',
      line: 'Signed out · 3 things waiting',
    });
    expect(error.waiting.map((w) => [w.kind, w.name])).toEqual([
      ['source', 'Calendar'],
      ['answer', 'Your Yes to Positioning'],
      ['automation', 'Morning briefing'],
    ]);
    expect(error.fixes.map((f) => [f.label, f.waits, f.run.kind])).toEqual([
      ['Reconnect', 'Waiting for Acme…', 'sign-in'],
    ]);
  });

  it('a date of the series finds its answer; another event has none', () => {
    const at = (id: string, series: string | null) => heldFor([error], source, { id, data: { series } });
    expect(at('another-date', 'series-1')?.problem?.words).toBe('Yes not sent');
    expect(at('item-2', null)).toBeNull();
  });

  it('a sign-in its provider let go is an error of its own when no source says it', () => {
    const [own] = know({ connections: [{ ...account, state: ConnectionState.NeedsReauth }] });
    expect(own).toMatchObject({
      key: placeOf.signIn('acme', 'calendar', 'noa'),
      title: 'Acme is signed out',
      waiting: [],
    });
    expect(know({ connections: [account] })).toEqual([]);
  });

  it('sources that miss the same driver are one line; one alone keeps its name', () => {
    const lost = (name: string) => fakeSource(name, 'gone', { health: 'config_error', error_code: 'unknown_provider' });
    expect(know({ sources: [lost('a'), lost('b')] }).map((e) => [e.name, e.waiting.length])).toEqual([
      ['2 sources of gone', 2],
    ]);
    expect(know({ sources: [lost('a')] }).map((e) => [e.name, e.waiting.length])).toEqual([['a', 0]]);
  });
});

describe('what a source says, and what fixes it', () => {
  const withAddress = { config: { feed: { address: true } } } as unknown as DataDriver;
  const throughBrowser = { offers: [{ preset: { channel: '' }, fields: ['browser'] }] } as unknown as DataDriver;
  it.each<[string, Fields, DataDriver | undefined, string, string, string[]]>([
    ['never set up', { status: 'setup' }, undefined, 'yellow', 'Not set up', ['setup', 'verify']],
    [
      'set up with a sign-in that is missing',
      { status: 'setup', setup_needs: [{ ...refused, state: 'missing' }] },
      undefined,
      'yellow',
      'Not set up',
      ['setup', 'verify'],
    ],
    ['not looked at yet', { status: 'new' }, undefined, 'yellow', 'Not checked', ['verify']],
    [
      'a file changed on both sides',
      { health: 'ok', error_code: 'write_back_held' },
      undefined,
      'yellow',
      'Needs you',
      ['pull'],
    ],
    [
      'an address that refuses',
      { health: 'config_error', error_code: 'access_denied' },
      withAddress,
      'red',
      'Refused',
      ['settings', 'verify'],
    ],
    [
      'an address that is gone',
      { health: 'config_error', error_code: 'not_found' },
      withAddress,
      'red',
      'Not found',
      ['settings', 'verify'],
    ],
    [
      'its browser is signed out',
      { health: 'config_error', error_code: 'browser_signed_out' },
      undefined,
      'red',
      'Signed out',
      ['verify'],
    ],
    [
      'its browser is gone',
      { health: 'config_error', error_code: 'browser_not_found' },
      undefined,
      'red',
      'Needs a browser',
      ['verify'],
    ],
    [
      'another account in its browser',
      { health: 'config_error', error_code: 'account_changed' },
      throughBrowser,
      'red',
      'Other account',
      ['verify'],
    ],
    [
      'another account anywhere else',
      { health: 'config_error', error_code: 'account_changed' },
      undefined,
      'red',
      'Stopped',
      ['diagnose', 'verify'],
    ],
    [
      'anything else',
      { health: 'config_error', error_code: 'odd', error_detail: 'Data source error: acme — no luck' },
      undefined,
      'red',
      'Stopped',
      ['diagnose', 'verify'],
    ],
  ])('%s', (_what, fields, spec, tone, chip, fixes) => {
    const problem = problemOf(fakeSource('s', 'acme', fields), spec);
    expect([problem?.tone, problem?.chip, problem?.fixes.map((f) => f.run.kind)]).toEqual([tone, chip, fixes]);
  });

  it.each<[string, Fields]>([
    ['working', {}],
    ['paused', { status: 'disabled' }],
    ['trying again by itself', { health: 'transient_error' }],
  ])('nothing is wrong with one that is %s', (_what, fields) => {
    expect(problemOf(fakeSource('s', 'acme', fields))).toBeNull();
  });
});

describe('an answer its calendar did not take', () => {
  const working: Fields = { status: 'active', health: 'ok', setup_needs: [], last_synced_at: ago(3) };
  it('is an error of its own while the calendar works, with Try again', () => {
    const [error] = know({ sources: [calendar(working)] });
    expect(error).toMatchObject({ name: 'Positioning', line: 'Yes not sent' });
    expect(error.fixes.map((f) => f.run.kind)).toEqual(['answer']);
  });
  it('is on its way, no error, once the calendar was read again', () => {
    const source = calendar({ ...working, last_synced_at: ago(1) });
    expect(know({ sources: [source] })).toEqual([]);
    expect(heldFor([], source, { id: 'item-1', data: { series: 'series-1' } })).toEqual({ problem: undefined });
  });
});

describe('an automation that failed', () => {
  const kinds = (over: Partial<Known>) => know(over).map((e) => [e.name, e.fixes[0].run.kind, e.listed]);
  it('is its own error, with Run again, when no source of its driver is broken, or more than one is', () => {
    expect(kinds({ automations: [automation()] })).toEqual([['Morning briefing', 'automation', true]]);
    const two = ['a', 'b'].map((name) => fakeSource(name, 'acme', { health: 'config_error', error_code: 'not_found' }));
    expect(kinds({ sources: two, automations: [automation({}, { data_driver: 'acme' })] })).toContainEqual([
      'Morning briefing',
      'automation',
      true,
    ]);
  });
  it('is over once the source that failed it was read since', () => {
    const source = fakeSource('a', 'acme', { last_synced_at: ago(0.5) });
    expect(know({ sources: [source], automations: [automation({}, { data_driver: 'acme' })] })).toEqual([]);
  });
  it('is not counted when it is off, or one of Flowpad’s own; its row still says it', () => {
    expect(kinds({ automations: [automation({ enabled: false })] })).toEqual([
      ['Morning briefing', 'automation', false],
    ]);
    expect(kinds({ automations: [automation({ group: 'builtin' })] })).toEqual([
      ['Morning briefing', 'automation', false],
    ]);
  });
  it('one that cannot run yet is yellow and opens', () => {
    const [error] = know({ automations: [automation({ then: [{ problem: 'Pick the agent to run.' }] }, null)] });
    expect(error).toMatchObject({
      tone: 'yellow',
      line: 'Cannot run',
      why: 'Pick the agent to run.',
      fixes: [{ label: 'Open' }, {}],
    });
  });
});

describe('dismissed', () => {
  const feed = (fields: Fields = {}) =>
    fakeSource('News', 'acme', { health: 'config_error', error_code: 'access_denied', ...fields });
  const target = `${placeOf.source(feed().id)}/error`;
  const dismissed = (fields: Fields, marks: Known['marks']) => know({ sources: [feed(fields)], marks })[0].dismissed;
  it('holds while the reason stays, and ends when it changes or the source worked in between', () => {
    expect(dismissed({}, put(target, 'access_denied'))).toBe(true);
    expect(dismissed({ error_code: 'not_found' }, put(target, 'access_denied'))).toBe(false);
    expect(dismissed({ last_synced_at: ago(0.5) }, put(target, 'access_denied'))).toBe(false);
  });
  it('an answer pressed after it brings the sign-in back; its error drops the answers it held', () => {
    const [mark, basis] = know({ sources: [calendar()], connections: [account] })[0].dismiss!.marks![0];
    expect(mark).toBe(`user-${USER}/error/acme/calendar/noa`);
    const with_ = (at: string) =>
      know({ sources: [calendar()], connections: [account], marks: put(mark, basis, at) })[0];
    expect(with_(ago(1)).dismissed).toBe(true);
    expect(with_(ago(3)).dismissed).toBe(false);
    expect(with_(ago(1)).dismiss?.answers?.map((a) => a.item)).toEqual(['item-1']);
  });
  it('nothing can be dismissed where it is not kept', () => {
    expect(know({ sources: [feed()], marks: null })[0].dismiss).toBeUndefined();
  });
});

describe('what was logged and what the app says of itself', () => {
  const alert = { id: 'e', level: 'error', title: 'News', message: 'offline', timestamp: 0 } as const;
  const said = (id: string, over: Partial<UserWarning> = {}) =>
    ({ id, icon: '', color: 'yellow', message: id, description: '', ...over }) as UserWarning;
  it('is listed, but not a second time when its source says it', () => {
    const feed = fakeSource('News', 'acme', { health: 'config_error', error_code: 'access_denied' });
    expect(know({ alerts: [alert] }).map((e) => e.fixes.map((f) => f.run.kind))).toEqual([['diagnose']]);
    expect(know({ sources: [feed], alerts: [{ ...alert, typeId: placeOf.source(feed.id) }] })).toHaveLength(1);
  });
  it('an update is no error; the broken ones come first', () => {
    const errors = know({ alerts: [alert], warnings: [said('slow'), said('update', { diagnosable: false })] });
    expect(errors.map((e) => [e.key, e.tone])).toEqual([
      ['e', 'red'],
      ['slow', 'yellow'],
    ]);
  });
  it('is said at no place', () => {
    expect(errorAt(know({ alerts: [alert] }), placeOf.source('x'))).toBeNull();
  });
});
