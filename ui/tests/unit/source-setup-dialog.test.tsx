/**
 * A source's Setup dialog, for any driver: it starts the source's own setup run on open, draws the run's
 * question in place, closes itself when the run it followed ends set up, and stays — with why, and a way
 * to run it again — when the run stops short or cannot start.
 */
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { ProjectSetupRun, SetupTreeResult } from '@sdk';
import { fakeSource } from './fake-source';

vi.mock('@src/components/ask/ask-claims', () => ({
  claimAskRun: () => () => {},
  openQuestionOf: () => Promise.resolve('q-1'),
}));
vi.mock('@src/components/ask/AskForm', () => ({
  AskForm: ({ questionId }: { questionId: string }) => <div data-testid="ask-form">{questionId}</div>,
}));

vi.mock('@src/components/data-sources/use-source-specs', () => ({
  useSourceSpecs: () => ({
    specs: [],
    specFor: (name: string) =>
      name === 'calendar' ? { signIn: () => ({ connector: 'google', group: 'calendar', credential: '' }) } : undefined,
    loading: false,
  }),
}));

import { dataManager, OAuthEventType, OAuthStatus, oauthService } from '@sdk';
import { SourceSetupDialog, pendingConnection } from '@src/components/setup-wizard/SourceSetupDialog';
import { SETUP_POLL_MS } from '@src/components/project-setup/use-setup-run';

const tree = (state: 'done' | 'failed' | 'running', detail = ''): SetupTreeResult => ({
  state,
  detail,
  total: 1,
  done: state === 'done' ? 1 : 0,
  ran: true,
  root: {
    id: 'data_source-1',
    label: 'work mail',
    level: 0,
    state,
    detail,
    prepare: null,
    run: null,
    children: [],
    shared: false,
  },
});

/** A source whose run reads as `states`, one per look (the last one repeats). */
function sourceWhoseRunReads(...states: ProjectSetupRun[]) {
  const source = fakeSource('work mail', 'gmail');
  const startSetup = vi.fn(() => Promise.resolve('run/1'));
  let look = 0;
  source.startSetup = startSetup;
  source.setupRun = () => Promise.resolve(states[Math.min(look++, states.length - 1)]);
  return { source, startSetup };
}

const idle: ProjectSetupRun = { run: 'run/1', running: false, tree: null };
const going: ProjectSetupRun = { run: 'run/1', running: true, tree: tree('running') };
const tick = () => act(() => vi.advanceTimersByTimeAsync(SETUP_POLL_MS));

describe('SourceSetupDialog', () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => {
    cleanup();
    vi.useRealTimers();
  });

  it('starts the source’s setup on open and draws its question in place', async () => {
    const { source, startSetup } = sourceWhoseRunReads(idle, going);
    render(<SourceSetupDialog source={source} onClose={() => {}} />);
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(startSetup).toHaveBeenCalledTimes(1);
    expect(screen.getByTestId('source-setup-running')).toBeTruthy();
    expect(screen.getByTestId('ask-form').textContent).toBe('q-1');
    expect(screen.queryByTestId('setup-tree')).toBeNull(); // no tree claiming "set up" beside an open question
  });

  it('signs in to the one of a provider’s sign-ins the driver reads through, which is the one then checked', async () => {
    const stopped = tree('failed');
    stopped.root!.children = [
      {
        ...stopped.root!, id: 'connection:google:calendar', label: 'Google sign-in',
        level: 1, state: 'failed', children: [],
      },
    ];
    const { source, startSetup } = sourceWhoseRunReads(idle, { ...idle, tree: stopped });
    source.provider = 'calendar';
    const connect = vi.spyOn(oauthService, 'connect').mockResolvedValue(undefined as never);
    render(<SourceSetupDialog source={source} onClose={() => {}} />);
    await act(() => vi.advanceTimersByTimeAsync(0));
    await tick();
    fireEvent.click(screen.getByRole('button', { name: /^Connect/ }));
    expect(connect).toHaveBeenCalledWith('google', undefined, undefined, {
      source: source.id,
      group: 'calendar',
      requester: expect.any(String),
    });
    // Cancel stops the wait: Connect can be pressed again.
    const button = screen.getByTestId<HTMLButtonElement>('source-setup-connect');
    expect(button.disabled).toBe(true);
    fireEvent.click(screen.getByTestId('source-setup-cancel'));
    expect(button.disabled).toBe(false);
    connect.mockRestore();

    // Drive finishing under the same provider leaves the calendar waiting; a calendar grant made elsewhere is it.
    const done = { provider: 'google', status: OAuthStatus.SUCCESS, attachSuccess: null };
    const started = startSetup.mock.calls.length;
    act(() => void dataManager.emit(OAuthEventType.OAUTH_FLOW_COMPLETE, { ...done, group: 'drive' }));
    expect(startSetup).toHaveBeenCalledTimes(started);
    act(() => void dataManager.emit(OAuthEventType.OAUTH_FLOW_COMPLETE, { ...done, group: 'calendar' }));
    expect(startSetup).toHaveBeenCalledTimes(started + 1);
  });

  it('closes itself, once, when the run it followed ends set up', async () => {
    const { source } = sourceWhoseRunReads(idle, { ...idle, tree: tree('done') });
    const onClose = vi.fn();
    render(<SourceSetupDialog source={source} onClose={() => onClose()} />);
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(onClose).not.toHaveBeenCalled();
    await tick();
    await tick();
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('while the source’s own check runs, says it is checking the sign-in', async () => {
    const checking = tree('running');
    const { source } = sourceWhoseRunReads({ ...going, tree: checking });
    render(<SourceSetupDialog source={source} onClose={() => {}} />);
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(screen.getByTestId('source-setup-running').textContent).toBe('Checking the sign-in…');
  });

  it('a tree an earlier run left set up does not close a dialog that has not run yet', async () => {
    const { source } = sourceWhoseRunReads({ ...idle, tree: tree('done') });
    source.startSetup = () => new Promise<string>(() => {});
    const onClose = vi.fn();
    render(<SourceSetupDialog source={source} onClose={onClose} />);
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(onClose).not.toHaveBeenCalled();
  });

  it('a run that stops short stays open with why, and offers to set up again', async () => {
    const { source, startSetup } = sourceWhoseRunReads(idle, {
      ...idle,
      tree: tree('failed', 'Gmail refused the login'),
    });
    const onClose = vi.fn();
    render(<SourceSetupDialog source={source} onClose={onClose} />);
    const again = () => screen.getByTestId<HTMLButtonElement>('source-setup-retry');
    expect(again().disabled).toBe(true); // there from the start, so its arrival moves nothing
    await act(() => vi.advanceTimersByTimeAsync(0));
    await tick();
    expect(onClose).not.toHaveBeenCalled();
    expect(again().disabled).toBe(false);
    expect(screen.getByTestId('setup-tree').textContent).toContain('Gmail refused the login');
    fireEvent.click(again());
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(startSetup).toHaveBeenCalledTimes(2);
  });

  it('with several accounts signed in and none chosen, asks which, ties the source to it and sets up again', async () => {
    const { source, startSetup } = sourceWhoseRunReads(idle, { ...idle, tree: tree('failed', 'Choose an account') });
    source.setup_needs = [
      {
        kind: 'connection',
        name: 'google',
        title: 'Google',
        state: 'choose_account',
        accounts: ['work@x.com', 'home@x.com'],
      },
    ];
    const setConnectionAccount = vi.fn(async () => {});
    source.setConnectionAccount = setConnectionAccount;
    render(<SourceSetupDialog source={source} onClose={vi.fn()} />);
    await act(() => vi.advanceTimersByTimeAsync(0));
    await tick();
    expect(screen.getByTestId('source-setup-account').textContent).toContain('Which Google account?');
    fireEvent.click(screen.getByTestId('source-setup-account-home@x.com'));
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(setConnectionAccount).toHaveBeenCalledWith('home@x.com');
    expect(startSetup).toHaveBeenCalledTimes(2);
  });

  it('a setup that cannot start says why, in the server’s words', async () => {
    const { source } = sourceWhoseRunReads(idle);
    source.startSetup = () =>
      Promise.reject(
        Object.assign(new Error('Request failed with status code 409'), {
          response: { data: { message: 'This source belongs to no project.' } },
        }),
      );
    render(<SourceSetupDialog source={source} onClose={() => {}} />);
    await act(() => vi.advanceTimersByTimeAsync(0));
    expect(screen.getByTestId('source-setup-refused').textContent).toBe('This source belongs to no project.');
    expect(screen.getByTestId('source-setup-retry')).toBeTruthy();
  });
});

describe('pendingConnection', () => {
  const signInTree: SetupTreeResult = {
    ...tree('failed'),
    root: {
      ...tree('failed').root!,
      children: [
        {
          id: 'connection:google',
          label: 'Google sign-in',
          level: 1,
          state: 'failed',
          detail: '',
          prepare: null,
          run: null,
          children: [],
          shared: false,
        },
      ],
    },
  };

  it('carries what the driver says the sign-in is for', () => {
    const needs = [
      {
        kind: 'connection',
        name: 'google',
        title: 'Google',
        why: 'List and read the files of the configured folder.',
        group: 'gmail',
      },
    ];
    // A refused sign-in's need names its group: Reconnect asks for that one, not the driver's default.
    expect(pendingConnection(signInTree, needs)).toEqual({
      nodeId: 'connection:google',
      provider: 'google',
      title: 'Google',
      why: 'List and read the files of the configured folder.',
      group: 'gmail',
    });
  });

  it('uses the group the step checks when two sign-ins share a provider', () => {
    const root = signInTree.root!;
    const id = 'connection:google:calendar';
    const grouped = { ...signInTree, root: { ...root, children: [{ ...root.children[0], id }] } };
    const needs = ['drive', 'calendar'].map((group) => ({
      kind: 'connection', name: 'google', title: 'Google', group, why: group,
    }));
    expect(pendingConnection(grouped, needs)).toMatchObject({
      nodeId: id, provider: 'google', group: 'calendar', why: 'calendar',
    });
  });

  it('has no reason when the driver gives none', () => {
    expect(pendingConnection(signInTree, [])?.why).toBe('');
  });
});
