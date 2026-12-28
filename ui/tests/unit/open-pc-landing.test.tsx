/**
 * `/open-pc/<agent id>`: the no-code probe decides between opening straight away (link mode) and asking for
 * an invite code; a code is sent without cookies, and each refusal reads as what the visitor can do about it. Of an
 * agent everybody shares, whoever is signed in joins, and whoever is not signs in first.
 */
import '@testing-library/jest-dom/vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, Route, Routes } from 'react-router';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const { dataManager } = await import('@sdk');
const { default: apiClient } = await import('@sdk/client');
const { default: OpenPcLanding } = await import('@src/pages/entry/OpenPcLanding');

const AGENT_ID = '11111111-2222-4333-8444-555555555555';
const URL = 'https://box.example/gate?x=1';

const hubError = (status: number, message: string, reason?: string, joins?: boolean) =>
  Object.assign(new Error(`Request failed with status code ${status}`), {
    response: { status, data: { message, ...(reason || joins ? { data: { reason, joins } } : {}) } },
  });

let assign: ReturnType<typeof vi.fn>;
const originalLocation = window.location;

beforeEach(() => {
  assign = vi.fn();
  Object.defineProperty(window, 'location', { configurable: true, value: { ...originalLocation, assign } });
  // The quiet agent-name read: a private agent refuses it.
  vi.spyOn(apiClient, 'get').mockRejectedValue(hubError(401, 'private'));
});

afterEach(() => {
  cleanup();
  sessionStorage.clear();
  vi.restoreAllMocks();
  Object.defineProperty(window, 'location', { configurable: true, value: originalLocation });
});

const renderPage = () =>
  render(
    <MemoryRouter initialEntries={[`/open-pc/${AGENT_ID}`]}>
      <Routes>
        <Route path="open-pc/:agentId" element={<OpenPcLanding />} />
      </Routes>
    </MemoryRouter>,
  );

/** The probe asks for a code; the code call answers `codeAnswer`. */
function codeMode(codeAnswer: () => Promise<unknown>) {
  return vi
    .spyOn(apiClient, 'post')
    .mockImplementation((_path: string, body?: unknown) =>
      (body as { code?: string })?.code ? codeAnswer() : Promise.reject(hubError(401, 'invite code required')),
    );
}

async function submitCode(code = 'WDJB-MJHT') {
  fireEvent.change(await screen.findByTestId('open-pc-code'), { target: { value: code } });
  fireEvent.click(screen.getByTestId('open-pc-open'));
}

describe('OpenPcLanding', () => {
  it('opens straight away in link mode', async () => {
    vi.spyOn(apiClient, 'post').mockResolvedValue({ workspace_url: URL });
    renderPage();
    await waitFor(() => expect(assign).toHaveBeenCalledWith(URL));
    expect(screen.queryByTestId('open-pc-code')).toBeNull();
  });

  it('asks for a code, then sends it without cookies and goes to the sandbox', async () => {
    const post = codeMode(() => Promise.resolve({ workspace_url: URL }));
    renderPage();
    expect(screen.getByTestId('open-pc-title')).toHaveTextContent('Open your sandbox');
    await submitCode();

    await waitFor(() => expect(assign).toHaveBeenCalledWith(URL));
    const [, body, config] = post.mock.calls[1];
    expect(body).toMatchObject({ code: 'WDJB-MJHT' });
    // What the phone says about itself rides along, for the hub's log (client-facts.ts).
    expect(body.client).toMatchObject({ cookies: expect.any(String), os: expect.any(String) });
    expect(config).toMatchObject({ adapter: 'fetch', withCredentials: false });
    // The probe sends no cookies either: a signed-in browser must still get the code box.
    expect(post.mock.calls[0][2]).toMatchObject({ adapter: 'fetch', withCredentials: false });
  });

  it('an invite link shows the code box with its code filled in and sends nothing before Open', async () => {
    Object.defineProperty(window, 'location', {
      configurable: true,
      value: { ...originalLocation, hash: '#code=ZN4T-JZR8', assign },
    });
    const post = vi.spyOn(apiClient, 'post').mockRejectedValue(hubError(403, 'caller has no role on this entity'));
    renderPage();
    expect(await screen.findByTestId('open-pc-code')).toHaveValue('ZN4T-JZR8');
    expect(post).not.toHaveBeenCalled();
  });

  it.each([
    [404, "this code doesn't work", undefined, "This code doesn't work. Check it, or ask whoever gave it to you."],
    [409, 'all sandboxes for this agent are in use', 'full', 'All sandboxes for this agent are in use right now.'],
    // Seen live: a missing repository read "all sandboxes are in use" -- the visitor waited for nothing.
    [
      409,
      'the project repository is missing on the hub; publish the project again',
      'not_ready',
      "This agent isn't ready to open yet: the project repository is missing on the hub; publish the project again",
    ],
    [409, 'agent movie is not open to visitors', 'closed', "This agent isn't shared anymore."],
    [429, 'too many tries -- try again later', undefined, 'Too many tries. Try again later.'],
  ])('says what a %s means, and keeps the code box', async (status, message, reason, shown) => {
    codeMode(() => Promise.reject(hubError(status, message, reason)));
    renderPage();
    await submitCode();

    expect(await screen.findByTestId('open-pc-error')).toHaveTextContent(shown);
    expect(screen.getByTestId('open-pc-code')).toBeInTheDocument();
    expect(assign).not.toHaveBeenCalled();
  });
});

describe('OpenPcLanding of an agent everybody shares', () => {
  const LANDING = 'https://app.flowpad.ai/deployment/22222222-2222-4222-8222-222222222222';
  const signIn = hubError(401, 'sign in to talk to this agent', 'sign_in', true);
  /** Who is signed in decides the join, by the cookies the anonymous knock leaves out. */
  const joining = (answer: () => Promise<unknown>) => vi.spyOn(dataManager, 'callAction').mockImplementation(answer);
  const at = (hash: string) =>
    Object.defineProperty(window, 'location', {
      configurable: true,
      value: { ...originalLocation, origin: 'https://app.flowpad.ai', pathname: `/open-pc/${AGENT_ID}`, hash, assign },
    });

  it('the public link takes a signed-in person where an invitation does', async () => {
    vi.spyOn(apiClient, 'post').mockRejectedValue(signIn);
    const join = joining(() => Promise.resolve({ redirect_url: LANDING }));
    renderPage();
    await waitFor(() => expect(assign).toHaveBeenCalledWith(LANDING));
    expect(join.mock.calls[0][0].bodyParameters).toEqual({ agent_id: AGENT_ID });
    expect(screen.getByTestId('open-pc-what')).toHaveTextContent(
      'A conversation with this agent, in your Flowpad account.',
    );
  });

  it('signed out: a code goes on by itself after the sign-in, and is not in the address it comes back to', async () => {
    at('#code=ZN4T-JZR8&join=1');
    vi.spyOn(apiClient, 'post').mockRejectedValue(signIn);
    const join = joining(() => Promise.reject(hubError(401, 'Authentication required')));
    renderPage();
    expect(screen.getByTestId('open-pc-what')).toHaveTextContent(
      'A conversation with this agent, in your Flowpad account.',
    );
    fireEvent.click(screen.getByTestId('open-pc-open'));
    fireEvent.click(await screen.findByTestId('open-pc-sign-in'));
    const login = decodeURIComponent(assign.mock.calls[0][0] as string);
    expect(login).toContain(`https://app.flowpad.ai/open-pc/${AGENT_ID}`);
    expect(login).not.toContain('ZN4T');

    cleanup();
    at('');
    join.mockImplementation(() => Promise.resolve({ redirect_url: LANDING }));
    renderPage();
    await waitFor(() => expect(assign).toHaveBeenCalledWith(LANDING));
    expect(join.mock.lastCall?.[0].bodyParameters).toEqual({ agent_id: AGENT_ID, code: 'ZN4T-JZR8' });
    expect(sessionStorage).toHaveLength(0);
  });

  it('a code somebody else used says so, and lets another be typed', async () => {
    vi.spyOn(apiClient, 'post').mockImplementation((_path: string, body?: unknown) =>
      Promise.reject(
        (body as { code?: string })?.code ? signIn : hubError(401, 'invite code required', undefined, true),
      ),
    );
    joining(() => Promise.reject(hubError(409, 'this code was already used by someone else', 'code_used')));
    renderPage();
    await submitCode();
    expect(await screen.findByTestId('open-pc-error')).toHaveTextContent('Someone else already used this code.');
    expect(screen.getByTestId('open-pc-code')).toBeEnabled();
  });
});
