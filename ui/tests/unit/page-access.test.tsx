/**
 * A page Flowpad did not open asks for permission: what the page says and does (`ts_sdk/src/page-access.ts`), and the
 * card that answers it in Flowpad. (The server half: tests/unit/test_page_access.py.)
 */
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { AxiosError, type InternalAxiosRequestConfig } from 'axios';
import { afterEach, beforeEach, describe, expect, it, type MockInstance, vi } from 'vitest';

import { apiClient, FSRef } from '@sdk';
import { addressWithKey } from '@sdk/page-state';
import { MessageValueCard } from '@src/components/conversation/MessageValueCard';
import { PageAccessCard } from '@src/components/conversation/PageAccessCard';

const REQUEST = '3b241101-e2bb-4255-8caf-4136c566a962';
const notice = () => document.querySelector('[data-testid="flowpad-page-error"]');
const offline = () => document.querySelector('[data-testid="flowpad-page-offline"]');

type Reply = object | number | null;
/** The local server: `reply` answers each call with a value, a refusal's status, or null for no answer at all. */
function server(reply: (path: string, body: { again?: boolean; decision?: string }) => Reply) {
  const calls: string[] = [];
  // eslint-disable-next-line @typescript-eslint/require-await -- an adapter answers with a promise
  apiClient.defaults.adapter = async (config: InternalAxiosRequestConfig) => {
    const path = String(config.url).replace(/^.*page-access\/?/, '');
    const body = config.data ? (JSON.parse(String(config.data)) as { again?: boolean; decision?: string }) : {};
    const answer = reply(path, body);
    calls.push(`${path} ${body.again ? 'again' : (body.decision ?? '')}`.trim());
    if (answer === null) throw new AxiosError('Network Error', 'ERR_NETWORK', config);
    if (typeof answer === 'number') {
      const headers = { 'x-flowpad-gate': path.endsWith('thing') ? 'request=1; state=missing' : '' };
      throw new AxiosError('refused', 'ERR_BAD_REQUEST', config, null, {
        status: answer,
        statusText: '',
        data: '',
        headers,
        config,
      });
    }
    return { status: 200, statusText: 'OK', headers: {}, config, data: { status: 'SUCCESS', data: answer } };
  };
  return calls;
}

beforeEach(() => {
  vi.useFakeTimers();
  notice()?.remove();
  offline()?.remove();
});
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.restoreAllMocks();
  apiClient.defaults.adapter = undefined;
});

describe('the page', () => {
  /** A fresh load of the page: its module state starts over. */
  async function load(baseURL = 'http://localhost:9007') {
    vi.stubGlobal('__FLOWPAD_API_URL__', 'http://localhost:9007');
    vi.resetModules();
    const { apiClient: client } = await import('@sdk/client');
    client.defaults.baseURL = baseURL;
    client.defaults.adapter = apiClient.defaults.adapter;
    return () => client.get('/thing').catch(() => undefined);
  }

  it('asks once however many calls are refused, waits, and says what was decided', async () => {
    let decided = 'waiting';
    const calls = server((path) =>
      path === 'ask' ? { status: 'waiting', ticket: 't' } : path === 'wait' ? { status: decided } : 403,
    );
    const call = await load();
    await Promise.all([call(), call(), call()]);
    await vi.advanceTimersByTimeAsync(0);

    expect(calls.filter((c) => c === 'ask')).toHaveLength(1);
    expect(notice()?.textContent).toContain('Approve it in Flowpad');

    decided = 'declined';
    await vi.advanceTimersByTimeAsync(1500);
    expect(notice()?.textContent).toContain('declined');
    await call();
    expect(calls.filter((c) => c.startsWith('ask'))).toEqual(['ask']);

    notice()?.querySelector('button')?.click();
    await vi.advanceTimersByTimeAsync(0);
    expect(calls.at(-1)).toBe('ask again');
    expect(notice()?.textContent).toContain('Approve it in Flowpad');
  });

  it.each([
    ['calls Flowpad itself, which it cannot read a refusal from', 'http://localhost:9007', null, null],
    ['calls through its dev server, which answers for a Flowpad that is down', '/api/v1', 403, 500],
  ])('that %s: asks, and asks anew after Flowpad restarted', async (_, baseURL, refused, down) => {
    let up = true;
    let known = true;
    const calls = server((path) => {
      if (!up) return down;
      if (path.endsWith('thing')) return refused;
      return path === 'ask' ? { status: 'waiting', ticket: 't' } : { status: known ? 'waiting' : 'unknown' };
    });
    const call = await load(baseURL);
    await call();
    await vi.advanceTimersByTimeAsync(0);
    expect(notice()?.textContent).toContain('Approve it in Flowpad');
    expect(offline()).toBeNull();

    up = false;
    await vi.advanceTimersByTimeAsync(1500);
    expect(offline()).not.toBeNull();

    [up, known] = [true, false];
    await vi.advanceTimersByTimeAsync(1500);
    expect(offline()).toBeNull();
    expect(calls.filter((c) => c === 'ask')).toHaveLength(2);
  });

  it('that may never ask keeps the plain notice', async () => {
    server(() => 403);
    await (
      await load()
    )();
    await vi.advanceTimersByTimeAsync(0);

    expect(notice()?.textContent).toContain('without permission');
    expect(notice()?.querySelector('button')).toBeNull();
  });

  it('opens its own address again as it was, with only the key changed, and never another site', () => {
    const page = {
      origin: 'http://localhost:5099',
      pathname: '/dock/x',
      search: '?a=b%20c&state=old&flag&stateKey=old',
      hash: '#part?2',
    };

    expect(addressWithKey(page, 'new')).toBe('http://localhost:5099/dock/x?a=b%20c&flag&state=new#part?2');
    expect(addressWithKey({ ...page, pathname: '//evil.example/x', search: '', hash: '' }, 'k')).toBe(
      'http://localhost:5099//evil.example/x?state=k',
    );
  });
});

describe('the card', () => {
  let show: (inView: boolean) => void;
  let hasFocus: MockInstance<() => boolean>;
  beforeEach(() => {
    vi.stubGlobal(
      'IntersectionObserver',
      class {
        constructor(report: (entries: { intersectionRatio: number }[]) => void) {
          show = (inView) => act(() => report([{ intersectionRatio: 0.5 }, { intersectionRatio: inView ? 1 : 0.5 }]));
        }
        observe() {}
        disconnect() {}
      },
    );
    hasFocus = vi.spyOn(document, 'hasFocus').mockReturnValue(true);
  });
  const settle = () => act(async () => void (await vi.advanceTimersByTimeAsync(0)));
  const button = (name: string) => screen.queryByTestId<HTMLButtonElement>(`page-access-${name}`);
  const open = { id: REQUEST, origin: 'http://localhost:5099', path: '/<b>x</b>', status: 'open' };
  const card = (value: unknown = { id: REQUEST }) =>
    render(<PageAccessCard value={value} fallback="localhost:5099 asks to use Flowpad" />);

  it('approves, then removes, and shows the path as plain text', async () => {
    const calls = server((_, { decision }) => ({
      ...open,
      status: { approve: 'approved', remove: 'removed' }[decision ?? ''] ?? 'open',
    }));
    card();
    await settle();
    expect(screen.getByTestId('page-access-card').textContent).toContain('running commands on this computer');
    expect(screen.getByTestId('page-access-path').textContent).toBe('/<b>x</b>');

    show(true);
    await act(async () => void (await vi.advanceTimersByTimeAsync(1000)));
    fireEvent.click(button('approve')!);
    await settle();
    fireEvent.click(button('remove')!);
    await settle();

    expect(calls).toEqual([REQUEST, `${REQUEST} approve`, `${REQUEST} remove`]);
    expect(screen.getByTestId('page-access-card').textContent).toContain('no longer use Flowpad');
  });

  it('is what a message with a request shows, whatever viewer a project brings for the kind', async () => {
    server(() => open);
    vi.spyOn(FSRef.prototype, 'read').mockResolvedValue(
      JSON.stringify({ spec_kind: 'page.access_request', id: REQUEST }),
    );
    render(<MessageValueCard localPath="/m/card.value.json" />);
    await settle();
    await settle();
    expect(button('reject')).not.toBeNull();
  });

  it('takes no Approve until it was in plain view for a second, and starts over when the window comes back', async () => {
    const calls = server(() => open);
    card();
    await settle();
    expect(button('approve')!.disabled).toBe(true);
    const bring = vi.fn();
    screen.getByTestId('page-access-card').scrollIntoView = bring;
    fireEvent.click(button('approve')!.parentElement!); // where a click on a disabled button lands
    expect(bring).toHaveBeenCalled();
    expect(calls).toEqual([REQUEST]);
    expect(button('reject')!.disabled).toBe(false);

    for (const [whole, focused] of [
      [false, true],
      [true, false],
    ]) {
      hasFocus.mockReturnValue(focused);
      show(whole);
      await act(async () => void (await vi.advanceTimersByTimeAsync(2000)));
      expect(button('approve')!.disabled).toBe(true);
    }

    hasFocus.mockReturnValue(true);
    show(true);
    await act(async () => void (await vi.advanceTimersByTimeAsync(999)));
    expect(button('approve')!.disabled).toBe(true);
    await act(async () => void (await vi.advanceTimersByTimeAsync(1)));
    expect(button('approve')!.disabled).toBe(false);

    fireEvent.focus(window);
    expect(button('approve')!.disabled).toBe(true);
  });

  it('offers nothing for a request the server does not know, a made-up id, or a window that may not answer', async () => {
    for (const [value, reply, says] of [
      [{ id: REQUEST }, 404, 'no longer open'],
      [{ id: '../graph/shell' }, open, 'no longer open'],
      [{ id: REQUEST }, 403, 'in Flowpad itself'],
    ] as const) {
      const calls = server(() => reply);
      card(value);
      await settle();
      expect(screen.getByTestId('page-access-card').textContent).toContain(says);
      expect(button('approve') ?? button('reject')).toBeNull();
      expect(calls).toHaveLength(value.id === REQUEST ? 1 : 0);
      cleanup();
    }
  });
});
