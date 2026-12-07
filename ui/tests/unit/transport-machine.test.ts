import { describe, expect, it } from 'vitest';
import { WorkerMode } from '@sdk/process/agentic-types';
import {
  INITIAL_TRANSPORT_STATE as INITIAL,
  step,
  transportGate,
  withAsk,
  type TransportEffect,
  type TransportInput,
  type TransportState,
} from '@sdk/process/transport/transport-machine';
import { seededRandom } from '../utils/seeded-random';

const PTY = WorkerMode.Interactive;
const CHAT = WorkerMode.CLI;
const SWITCH = (mode: WorkerMode): TransportEffect => ({ type: 'switch', mode });
const RELOAD: TransportEffect = { type: 'reload_history' };

const input = (over: Partial<TransportInput> = {}): TransportInput => ({
  mode: PTY,
  key: 'terminal',
  actual: PTY,
  working: false,
  held: false,
  ...over,
});
const see = (state: TransportState, over: Partial<TransportInput> = {}) =>
  step(state, { type: 'input', input: input(over) });
/** A session first seen on a PTY in the terminal: settled, nothing pending. */
const settled = see(INITIAL).state;
const toChat = { mode: CHAT, key: 'chat' };

describe('transport machine — one rule per case', () => {
  it('opening a session on the transport it already has does nothing', () => {
    expect(see(INITIAL)).toEqual({
      state: { input: input(), settledKey: 'terminal', inFlight: null, wait: null },
      effects: [],
    });
  });

  it('a first sight on the other transport switches', () => {
    expect(see(INITIAL, { actual: CHAT }).effects).toEqual([SWITCH(PTY)]);
  });

  it('does not repeat an answered request when something else moves the transport', () => {
    expect(see(settled, { actual: CHAT }).effects).toEqual([]);
  });

  it('leaving the terminal switches, says so, and reloads the transcript when it lands', () => {
    const asked = see(settled, toChat);
    expect(asked.effects).toEqual([SWITCH(CHAT)]);
    expect(asked.state.wait).toBe('switching');
    const landed = step(asked.state, { type: 'switched' });
    expect(landed).toEqual({
      state: { input: input({ ...toChat, actual: CHAT }), settledKey: 'chat', inFlight: null, wait: null },
      effects: [RELOAD],
    });
  });

  it('waits out a turn in flight, then switches', () => {
    const waiting = see(settled, { ...toChat, working: true });
    expect(waiting).toMatchObject({ state: { wait: 'busy', settledKey: 'terminal' }, effects: [] });
    expect(see(waiting.state, toChat).effects).toEqual([SWITCH(CHAT)]);
  });

  it('does not switch while the owning panel is still starting the session', () => {
    const held = see(settled, { ...toChat, held: true });
    expect(held).toMatchObject({ state: { settledKey: 'terminal' }, effects: [] });
    expect(see(held.state, toChat).effects).toEqual([SWITCH(CHAT)]);
  });

  it('runs one switch at a time and follows a change of mind when it lands', () => {
    const asked = see(settled, toChat);
    const changedMind = see(asked.state);
    expect(changedMind.effects).toEqual([]);
    expect(step(changedMind.state, { type: 'switched' }).effects).toEqual([RELOAD, SWITCH(PTY)]);
  });

  it('a switch that lands after the session left the screen is not followed by another', () => {
    const changedMind = see(see(settled, toChat).state);
    const left = step(changedMind.state, { type: 'release' });
    expect(step(left.state, { type: 'switched' }).effects).toEqual([RELOAD]);
  });

  it('background work is a wait, retried on the next input; a failure clears the wait', () => {
    const asked = see(settled, toChat);
    const refused = step(asked.state, { type: 'refused_background' });
    expect(refused).toMatchObject({ state: { wait: 'background', inFlight: null }, effects: [] });
    expect(see(refused.state, toChat).effects).toEqual([SWITCH(CHAT)]);
    expect(step(asked.state, { type: 'failed' })).toMatchObject({ state: { wait: null, inFlight: null }, effects: [] });
  });

  it('a chat already on the headless transport reloads its transcript, once the turn ended', () => {
    const headless = see(INITIAL, { ...toChat, actual: CHAT }).state;
    const midTurn = see(headless, { mode: CHAT, key: 'vibe', actual: CHAT, working: true });
    expect(midTurn).toMatchObject({ state: { settledKey: 'chat' }, effects: [] });
    expect(see(midTurn.state, { mode: CHAT, key: 'vibe', actual: CHAT })).toMatchObject({
      state: { settledKey: 'vibe' },
      effects: [RELOAD],
    });
  });

  it('a screen that states no transport never switches, whatever the session is doing', () => {
    for (const actual of [PTY, CHAT]) {
      for (const working of [false, true]) {
        for (const held of [false, true]) {
          const first = see(INITIAL, { mode: null, key: 'workspace', actual, working, held });
          expect(first.effects, `first sight ${actual}`).toEqual([]);
          // …nor when it follows a screen that stated the OTHER transport and was answered.
          const other = actual === PTY ? CHAT : PTY;
          const answered = see(INITIAL, { mode: other, key: 'tab', actual: other }).state;
          const moved = see(answered, { mode: null, key: 'workspace', actual, working, held });
          expect(moved.effects.filter((effect) => effect.type === 'switch'), `after a tab ${actual}`).toEqual([]);
        }
      }
    }
  });

  it('it still reloads a chat transcript once, after the turn', () => {
    const onChatTab = see(INITIAL, { ...toChat, actual: CHAT }).state;
    const midTurn = see(onChatTab, { mode: null, key: 'workspace', actual: CHAT, working: true });
    expect(midTurn.effects).toEqual([]);
    const idle = see(midTurn.state, { mode: null, key: 'workspace', actual: CHAT });
    expect(idle.effects).toEqual([RELOAD]);
    expect(see(idle.state, { mode: null, key: 'workspace', actual: CHAT }).effects).toEqual([]);
  });

  it('a switch still in flight when the screen stops stating a transport lands and is not followed', () => {
    const asked = see(settled, toChat);
    const inWorkspace = see(asked.state, { mode: null, key: 'workspace' });
    expect(inWorkspace.effects).toEqual([]);
    // One reload for the landing — not a second one for the screen's own key.
    expect(step(inWorkspace.state, { type: 'switched' })).toMatchObject({
      state: { settledKey: 'workspace', inFlight: null, wait: null },
      effects: [RELOAD],
    });
  });

  it('a wait ends when the screen returns to the request already answered', () => {
    const waiting = see(settled, { ...toChat, working: true });
    expect(waiting.state.wait).toBe('busy');
    expect(see(waiting.state, { working: true }).state.wait).toBeNull();
  });

  it('a pick on a screen that states none is a request under its own key', () => {
    const screen = input({ mode: null, key: 'workspace' });
    expect(withAsk(screen, null)).toBe(screen);
    expect(withAsk(screen, { mode: CHAT, key: 'ask#1' })).toEqual({ ...screen, mode: CHAT, key: 'ask#1' });
    // A screen that states a transport is not overridden by an old pick.
    expect(withAsk(input(), { mode: CHAT, key: 'ask#1' })).toEqual(input());

    const inWorkspace = see(settled, { mode: null, key: 'workspace' }).state;
    const pick = (state: TransportState, ask: { mode: WorkerMode; key: string }, actual: WorkerMode) =>
      step(state, { type: 'input', input: withAsk({ ...screen, actual }, ask) });
    const first = pick(inWorkspace, { mode: CHAT, key: 'ask#1' }, PTY);
    expect(first.effects).toEqual([SWITCH(CHAT)]);
    const onChat = step(first.state, { type: 'switched' }).state;
    // Answered once: the screen stands on that pick and it is not repeated…
    expect(pick(onChat, { mode: CHAT, key: 'ask#1' }, CHAT).effects).toEqual([]);
    expect(pick(onChat, { mode: CHAT, key: 'ask#1' }, PTY).effects).toEqual([]);
    // …and a second pick in the same visit is answered too.
    expect(pick(onChat, { mode: PTY, key: 'ask#2' }, CHAT).effects).toEqual([SWITCH(PTY)]);
  });

  it('the gate refuses a switch only while a turn is in flight', () => {
    expect(transportGate(PTY, true, PTY)).toEqual({ needsSwitch: false, route: null, blocked: false });
    expect(transportGate(PTY, false, CHAT)).toEqual({ needsSwitch: true, route: 'switch-mode', blocked: false });
    expect(transportGate(CHAT, true, PTY)).toEqual({ needsSwitch: true, route: 'switch-mode', blocked: true });
  });
});

const SCREENS: Array<[string, WorkerMode | null]> = [
  ['workspace', null],
  ['chat', CHAT],
  ['terminal', PTY],
];

/** One random life of a session: the screen, the worker and the server all move. */
function runSeed(seed: number): void {
  const random = seededRandom(seed);
  const pick = <T>(items: T[]): T => items[Math.floor(random() * items.length)];
  let state = INITIAL;
  let world = input({ actual: pick([PTY, CHAT]) });
  let shown = true;
  // The latest pick made where the screen states none — kept as the controller keeps it.
  let ask: { mode: WorkerMode; key: string } | null = null;
  const at = (what: string) => `seed ${seed}: ${what}`;

  let running = 0;
  const apply = (event: Parameters<typeof step>[1]) => {
    if (event.type !== 'input' && event.type !== 'release') running--;
    const result = step(state, event);
    state = result.state;
    for (const effect of result.effects) {
      if (effect.type === 'switch') {
        expect(++running, at('a second switch while one is in flight')).toBe(1);
        expect(state.input?.working || state.input?.held, at('a switch mid-turn or while held')).toBe(false);
        expect(effect.mode, at('a switch to the transport it is on')).not.toBe(state.input?.actual);
        // A switch is always somebody's request: a stated transport, or a pick.
        expect(state.input?.mode, at('a switch nobody asked for')).toBe(effect.mode);
      } else if (event.type === 'input') {
        expect(event.input, at('a transcript reload mid-turn')).toMatchObject({ actual: CHAT, working: false });
      }
    }
  };
  const report = () => shown && apply({ type: 'input', input: withAsk(world, ask) });
  const settleFlight = (outcome: 'switched' | 'refused_background' | 'failed') => {
    if (!state.inFlight) return;
    if (outcome === 'switched') world = { ...world, actual: state.inFlight.mode };
    apply({ type: outcome });
  };

  for (let i = 0; i < 60; i++) {
    const roll = random();
    if (roll < 0.2) {
      const [key, mode] = pick(SCREENS);
      world = { ...world, key, mode };
      if (mode !== null) ask = null;
    } else if (roll < 0.27) {
      if (world.mode === null) ask = { mode: pick([PTY, CHAT]), key: `ask#${i}` };
    } else if (roll < 0.4) world = { ...world, working: !world.working };
    else if (roll < 0.5) world = { ...world, held: !world.held };
    else if (roll < 0.55) world = { ...world, actual: pick([PTY, CHAT]) };
    else if (roll < 0.85) settleFlight(pick(['switched', 'switched', 'refused_background', 'failed']));
    else if (roll < 0.93) {
      shown = !shown;
      if (!shown) {
        apply({ type: 'release' });
        ask = null;
      }
    }
    report();
  }

  // Everything calms down and the screen asks for something new: it gets it.
  settleFlight('switched');
  shown = true;
  const wanted = world.actual === PTY ? CHAT : PTY;
  ask = null;
  world = { ...world, key: 'last', mode: wanted, working: false, held: false };
  for (let i = 0; i < 4; i++) {
    report();
    settleFlight('switched');
  }
  expect(state, at('the last request was not followed')).toMatchObject({
    settledKey: 'last',
    inFlight: null,
    wait: null,
    input: { actual: wanted },
  });
}

describe('transport machine — random lives', () => {
  it('holds its rules over 3000 seeded sequences', () => {
    for (let seed = 1; seed <= 3000; seed++) runSeed(seed);
  });

  it('two windows on one session never switch it back and forth', () => {
    let actual: WorkerMode = PTY;
    let switches = 0;
    const windows = [
      { state: INITIAL, key: 'terminal', mode: PTY },
      { state: INITIAL, key: 'chat', mode: CHAT },
    ];
    for (let round = 0; round < 10; round++) {
      for (const win of windows) {
        const seen = step(win.state, { type: 'input', input: input({ key: win.key, mode: win.mode, actual }) });
        win.state = seen.state;
        if (!seen.effects.some((effect) => effect.type === 'switch')) continue;
        switches++;
        actual = win.mode;
        win.state = step(win.state, { type: 'switched' }).state;
      }
    }
    expect(switches).toBe(1);
  });

  it('a workspace beside a terminal tab never switches the session; one pick switches it once', () => {
    let actual: WorkerMode = PTY;
    let switches = 0;
    const windows: Array<{ state: TransportState; screen: TransportInput; ask: { mode: WorkerMode; key: string } | null }> = [
      { state: INITIAL, screen: input({ mode: null, key: 'workspace' }), ask: null },
      { state: INITIAL, screen: input({ mode: PTY, key: 'terminal' }), ask: null },
    ];
    const round = () => {
      for (const win of windows) {
        const seen = step(win.state, { type: 'input', input: withAsk({ ...win.screen, actual }, win.ask) });
        win.state = seen.state;
        const asked = seen.effects.find((effect) => effect.type === 'switch');
        if (asked?.type !== 'switch') continue;
        switches++;
        actual = asked.mode;
        win.state = step(win.state, { type: 'switched' }).state;
      }
    };
    for (let i = 0; i < 10; i++) round();
    expect(switches).toBe(0);

    windows[0].ask = { mode: CHAT, key: 'ask#1' };
    for (let i = 0; i < 10; i++) round();
    expect(switches).toBe(1);
    expect(actual).toBe(CHAT);
  });
});
