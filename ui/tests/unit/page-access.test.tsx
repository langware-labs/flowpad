/**
 * A page Flowpad did not open asks for permission: what the page says and does (`ts_sdk/src/apps/page-access.ts`), and what
 * counts as an answer in Flowpad. (Its table: shipped-conversation-apps; the server half: tests/unit/test_page_access.py.)
 */
import { act, cleanup, render, renderHook } from '@testing-library/react';
import { AxiosError, type InternalAxiosRequestConfig } from 'axios';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { apiClient, FSRef } from '@sdk';
import { addressWithKey } from '@sdk/apps/page-key';
import { runAction, type ActionContext } from '@src/components/conversation-app/actions';
import { useFocusedFor } from '@src/lib/focused-for';
import { MessageValueCard } from '@src/components/conversation/MessageValueCard';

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

describe('the answer in Flowpad', () => {
  const answer = (focusedFor: number, decision: string, request = REQUEST) =>
    runAction({ shipped: true, pressed: false }, { focusedFor: () => focusedFor } as ActionContext, 'page_access.decide', { request, decision });

  it('approves only for a person who was in this window for a second; the other answers wait for nothing', async () => {
    const calls = server(() => ({ id: REQUEST }));
    await expect(answer(999, 'approve')).rejects.toThrow('Read the request first');
    await answer(1000, 'approve');
    await answer(0, 'reject');
    await answer(0, 'remove');
    expect(calls).toEqual([`${REQUEST} approve`, `${REQUEST} reject`, `${REQUEST} remove`]);
  });
  it('is never for a made-up id, a made-up answer, or an app that did not come with Flowpad', async () => {
    const calls = server(() => ({}));
    await expect(answer(5000, 'approve', '../graph/shell')).rejects.toThrow();
    await expect(answer(5000, 'delete')).rejects.toThrow();
    await expect(
      runAction({ shipped: false, pressed: true }, {} as ActionContext, 'page_access.decide', { request: REQUEST, decision: 'reject' }),
    ).rejects.toThrow('may not');
    expect(calls).toEqual([]);
  });
  it('is not for a window that is itself a page that was let in', async () => {
    server(() => 403);
    expect(await runAction({ shipped: true, pressed: false }, {} as ActionContext, 'page_access.state')).toBeNull();
  });

  it('counts the time in the window from when the person came back', () => {
    const focus = vi.spyOn(document, 'hasFocus').mockReturnValue(true);
    const { result } = renderHook(() => useFocusedFor(true));
    const after = (ms: number) => (vi.advanceTimersByTime(ms), result.current());
    expect(after(1500)).toBeGreaterThanOrEqual(1400);
    focus.mockReturnValue(false);
    expect(after(200)).toBe(0);
    focus.mockReturnValue(true);
    expect(after(500)).toBeLessThan(1000);
  });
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

  it('of an app that was let in before opens again at once, and asks nobody', async () => {
    const calls = server((path) => (path === 'ask' ? { status: 'approved', ticket: 't', key: 'k'.repeat(32) } : 403));
    const call = await load();
    const replace = vi.fn();
    vi.stubGlobal('location', { ...window.location, origin: 'http://localhost:5099', pathname: '/x', search: '', hash: '', replace });
    await call();
    expect(notice(), 'nobody refused it: it says nothing while Flowpad answers').toBeNull();
    await vi.advanceTimersByTimeAsync(5000);
    expect(replace.mock.calls).toEqual([[`http://localhost:5099/x?state=${'k'.repeat(32)}`]]);
    expect(calls.filter((c) => c === 'wait')).toEqual([]);
    expect(notice()).toBeNull();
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

it('an old message with a request is its text, whatever viewer a project brings for the kind', async () => {
  vi.spyOn(FSRef.prototype, 'read').mockResolvedValue(JSON.stringify({ spec_kind: 'page.access_request', id: REQUEST }));
  const { container } = render(<MessageValueCard localPath="/m/card.value.json" fallback="localhost:5099 asks" foreign={false} />);
  await act(async () => void (await vi.advanceTimersByTimeAsync(0)));
  expect(container.innerHTML).toBe('localhost:5099 asks');
});
