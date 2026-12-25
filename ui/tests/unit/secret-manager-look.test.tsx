/** The one table every vault and cloud account is drawn from: each state has one dot, one word and at most one button. */
import { renderHook } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { OpenFailure, VaultAccess, type CloudAccessState, type VaultAccessState } from '@sdk';
import {
  AccessAct,
  AccessState,
  accountState,
  shownState,
  useAccessLook,
  vaultState,
  type AccessAbout,
} from '@src/components/credentials/access-look';

const VAULT: AccessAbout = { kind: 'vault', title: '1Password', inBrowser: false, tool: 'op', idleMinutes: 10 };
const ACCOUNT: AccessAbout = { kind: 'account', title: 'Google Cloud', inBrowser: true };
const drawn = (state: AccessState, about: AccessAbout) => {
  const look = renderHook(() => useAccessLook()).result.current(state, about);
  return [look.tone, look.word, look.button?.label, look.button?.main, look.asks];
};

describe('every state is drawn', () => {
  // A state added without a look is a missing row here, and a type error in the table.
  it.each<[AccessState, unknown[], unknown[]]>([
    [AccessState.CHECKING, ['busy', 'Checking…', undefined, undefined, false], ['busy', 'Checking…', undefined, undefined, false]],
    [AccessState.INSTALLING, ['busy', 'Installing…', undefined, undefined, false], ['busy', 'Installing…', undefined, undefined, false]],
    [AccessState.NOT_INSTALLED, ['none', 'Not installed', 'Install', true, true], ['none', 'Not installed', 'Install', true, true]],
    [AccessState.SHUT, ['rest', 'Locked', 'Unlock', false, false], ['rest', 'Signed out', 'Sign in', false, false]],
    [AccessState.NEEDED, ['ask', 'Locked · 2 sessions wait', 'Unlock', true, true], ['ask', 'Signed out · 2 sessions wait', 'Sign in', true, true]],
    [AccessState.WAITING, ['busy', 'Approve in 1Password', 'Cancel', false, true], ['busy', 'Finish in your browser', 'Cancel', false, true]],
    [AccessState.OPEN, ['ok', 'Unlocked', undefined, undefined, false], ['ok', 'Signed in', undefined, undefined, false]],
    [AccessState.DENIED, ['bad', 'No access', 'Request access', true, true], ['bad', 'No access', 'Request access', true, true]],
    [AccessState.FAILED, ['bad', 'Did not unlock', 'Try again', true, true], ['bad', 'Did not sign in', 'Try again', true, true]],
    [AccessState.UNKNOWN, ['rest', 'Not known', 'Unlock', false, false], ['rest', 'Not known', 'Sign in', false, false]],
  ])('%s', (state, vault, account) => {
    expect(drawn(state, { ...VAULT, sessions: 2 })).toEqual(vault);
    expect(drawn(state, { ...ACCOUNT, sessions: 2 })).toEqual(account);
  });

  it('no state is left out of the table above', () => {
    expect(Object.values(AccessState)).toHaveLength(10);
  });
});

it('what is said beside a state', () => {
  const look = renderHook(() => useAccessLook()).result.current;
  expect(look(AccessState.OPEN, VAULT).tip).toBe('1Password locks itself after 10 minutes without use');
  expect(look(AccessState.NOT_INSTALLED, VAULT).tip).toBe('The 1Password command line (op) is not on this computer');
  expect(look(AccessState.DENIED, { ...VAULT, account: 'noa@acme.test' }).why).toBe(
    'noa@acme.test may not read this vault. Its owner can add you.',
  );
  const why = (failure: OpenFailure) => look(AccessState.FAILED, { ...VAULT, failure, detail: 'exit 1' }).why;
  expect(why(OpenFailure.DISMISSED)).toBe('The request was dismissed in 1Password.');
  expect(why(OpenFailure.TIMED_OUT)).toBe('1Password got no answer in time.');
  expect(why(OpenFailure.OTHER)).toBe('exit 1');
  expect(look(AccessState.SHUT, { ...VAULT, canOpen: false }).button).toBeUndefined();
  expect(look(AccessState.NEEDED, { ...VAULT, need: { word: '2 values wait', label: 'Unlock and fetch' } })).toMatchObject({
    word: 'Locked · 2 values wait',
    waits: '2 values wait',
    button: { label: 'Unlock and fetch', main: true },
  });
});

describe('the state is read from what the backend says', () => {
  const access = (over: Partial<VaultAccessState>): VaultAccessState => ({
    state: VaultAccess.SEALED, can_open: true, can_close: false, detail: '', waiting: false, failure: OpenFailure.NONE,
    denied: false, account: '', sessions: 0, ...over,
  });
  it.each<[string, Partial<VaultAccessState> | null, AccessState]>([
    ['nobody asked yet', null, AccessState.CHECKING],
    ['locked', {}, AccessState.SHUT],
    ['locked, a session was refused', { sessions: 1 }, AccessState.NEEDED],
    ['the last unlock failed', { sessions: 1, failure: OpenFailure.DISMISSED }, AccessState.FAILED],
    ['an unlock runs, whatever was known', { waiting: true, failure: OpenFailure.OTHER }, AccessState.WAITING],
    ['open', { state: VaultAccess.OPEN }, AccessState.OPEN],
    ['open, this vault refuses the account', { state: VaultAccess.OPEN, denied: true }, AccessState.DENIED],
    ['not installed', { state: VaultAccess.NOT_INSTALLED }, AccessState.NOT_INSTALLED],
    ['the manager does not say', { state: VaultAccess.UNKNOWN }, AccessState.UNKNOWN],
  ])('a vault: %s', (_what, over, state) => {
    expect(vaultState(over && access(over))).toBe(state);
  });
  it('a screen that waits for a locked vault makes it needed', () => {
    expect(vaultState(access({}), true)).toBe(AccessState.NEEDED);
    expect(vaultState(access({ state: VaultAccess.OPEN }), true)).toBe(AccessState.OPEN);
  });

  it.each<[Partial<CloudAccessState> | null, AccessState]>([
    [null, AccessState.CHECKING],
    [{ state: 'signed_in' }, AccessState.OPEN],
    [{ state: 'signed_out' }, AccessState.SHUT],
    [{ state: 'signed_out', failed: true }, AccessState.FAILED],
    [{ state: 'signed_out', failed: true, waiting: true }, AccessState.WAITING],
    [{ state: 'not_installed' }, AccessState.NOT_INSTALLED],
  ])('an account: %o', (over, state) => {
    expect(accountState(over as CloudAccessState | null)).toBe(state);
  });

  it('what this window asked for shows until the answer comes', () => {
    expect(shownState(AccessState.SHUT, AccessAct.OPEN, null)).toBe(AccessState.WAITING);
    expect(shownState(AccessState.WAITING, AccessAct.CANCEL, null)).toBe(AccessState.CHECKING);
    expect(shownState(AccessState.OPEN, 'close', null)).toBe(AccessState.CHECKING);
    expect(shownState(AccessState.OPEN, 'menu', null)).toBe(AccessState.OPEN);
    expect(shownState(AccessState.SHUT, null, AccessAct.OPEN)).toBe(AccessState.FAILED);
    expect(shownState(AccessState.OPEN, null, 'menu')).toBe(AccessState.OPEN);
  });
});
