import { Agent, joinSharedAgent, navigator as sdkNavigator } from '@sdk';
import apiClient from '@sdk/client';
import { Trans, useLingui } from '@lingui/react/macro';
import { Loader2 } from 'lucide-react';
import { useEffect, useRef, useState, type FormEvent } from 'react';
import { useParams } from 'react-router';

import { RuntimeStrip } from '@src/components/top-nav-bar/RuntimeStrip';
import { Button } from '@src/components/ui/button';
import { Input } from '@src/components/ui/input';
import { errorDetail, errorMessage, errorStatus } from '@src/lib/error-message';

import { clientFacts } from './client-facts';
import { useAnonymousAgent } from './launch-target';

interface Opened {
  node_typeid?: string;
  workspace_url?: string;
}

/**
 * `POST agent/<id>/visitor-sandbox`. `anonymous` sends NO cookies (the fetch adapter maps
 * `withCredentials: false` to `credentials: 'omit'`; XHR would send same-origin cookies regardless), so a
 * signed-in browser is still a visitor — the hub refuses a signed-in caller who holds no role on the agent
 * before the action runs. A code is always sent that way. Only link mode needs cookies: it keys the
 * visitor on its `_vid` cookie.
 */
export function openVisitorSandbox(agentId: string, code?: string, anonymous = Boolean(code)): Promise<Opened> {
  const path = `/api/v1/graph/${Agent.type}/${encodeURIComponent(agentId)}/visitor-sandbox`;
  // `client`: what this phone says about itself, for the hub's log only (`client-facts.ts`).
  const body = { ...(code ? { code } : {}), client: clientFacts() };
  return anonymous
    ? apiClient.post<Opened>(path, body, { adapter: 'fetch', withCredentials: false })
    : apiClient.post<Opened>(path, body);
}

/** The hub asks for a code: the agent is in invite-code mode. */
const codeRequired = (e: unknown) => errorStatus(e) === 401 && /code required/i.test(errorDetail(e));

/** What the hub says about a refused open, besides its words. */
const refusalData = (e: unknown) =>
  (e as { response?: { data?: { data?: { reason?: unknown; joins?: unknown } } } } | null)?.response?.data?.data;

/** The hub's `data.reason` on a refused open (`full` | `closed` | `not_ready` | `sign_in` | `code_used`), if any. */
export function refusalReason(e: unknown): string | null {
  const reason = refusalData(e)?.reason;
  return typeof reason === 'string' ? reason : null;
}

/** Where a code waits for its visitor to come back from sign-in: never in the address they come back to. */
const codeKey = (agentId: string) => `open-pc-code-${agentId}`;

/**
 * `/open-pc/<agent id>` — the way into an agent by its public link or an invite code. What opens is the deployment's:
 *
 * - private: a sandbox of the visitor's own. Link mode opens straight away; code mode asks for the invite code, and the
 *   same code always opens the same sandbox. No sign-in is ever offered. The answer is the box's gated url, followed once.
 * - shared: a conversation with the one agent everybody shares, as an email invitation to it opens (`DeploymentLanding`).
 *   It belongs to a person, so the hub answers that they have to sign in (`data.reason: sign_in`), and whoever is signed
 *   in joins.
 */
export default function OpenPcLanding() {
  const { t } = useLingui();
  // Trimmed: a copied or clicked link can carry a trailing newline (`%0A`), which the hub reads as another id.
  const agentId = (useParams().agentId ?? '').trim();
  const agent = useAnonymousAgent(agentId || null);
  const name = agent ? agent.getDisplayName() || agent.name : '';
  // An invite link (`#code=…`) just shows the code box with the code filled in; nothing is sent until Open.
  const [fragment] = useState(() => new URLSearchParams(window.location.hash.slice(1)));
  const linkCode = fragment.get('code') ?? '';
  // Back from sign-in with a code that was already sent: it goes on by itself.
  const [sentCode] = useState(() => (linkCode ? '' : (sessionStorage.getItem(codeKey(agentId)) ?? '')));
  const [phase, setPhase] = useState<'probing' | 'code' | 'opening' | 'sign-in' | 'failed'>(
    linkCode ? 'code' : 'probing',
  );
  // Whether it opens a conversation and not a sandbox; null until the hub said.
  const [joins, setJoins] = useState<boolean | null>(linkCode ? fragment.get('join') === '1' : sentCode ? true : null);
  const [askCode, setAskCode] = useState(Boolean(linkCode || sentCode));
  const [code, setCode] = useState(linkCode || sentCode);
  const [problem, setProblem] = useState<string | null>(null);

  const problemOf = (e: unknown, withCode: boolean, fallback = t`Couldn't open a sandbox.`): string => {
    const status = errorStatus(e);
    if (status === 404 && withCode) return t`This code doesn't work. Check it, or ask whoever gave it to you.`;
    if (status === 409) {
      // The hub says which 409 it is: only "full" passes by waiting; anything else the owner has to fix.
      if (refusalReason(e) === 'full')
        return t`All sandboxes for this agent are in use right now. Try again in a few minutes.`;
      if (refusalReason(e) === 'closed') return t`This agent isn't shared anymore. Ask whoever gave you the link.`;
      if (refusalReason(e) === 'code_used')
        return t`Someone else already used this code. Ask whoever gave it to you for a new one.`;
      const why = errorDetail(e);
      return why
        ? t`This agent isn't ready to open yet: ${why} Tell whoever gave you the code.`
        : t`This agent isn't ready to open yet. Tell whoever gave you the code.`;
    }
    if (status === 429) return t`Too many tries. Try again later.`;
    return errorMessage(e, fallback);
  };

  const go = (opened: Opened) => {
    if (!opened?.workspace_url) throw new Error(t`Couldn't open a sandbox.`);
    window.location.assign(opened.workspace_url);
  };

  /** Into the one agent everybody shares, as whoever is signed in here; signed out, the page asks for that first. */
  const join = async (withCode: string) => {
    try {
      window.location.assign((await joinSharedAgent(agentId, withCode)).redirect_url);
    } catch (e) {
      if (errorStatus(e) === 401 && !codeRequired(e)) return setPhase('sign-in');
      setAskCode(Boolean(withCode) || codeRequired(e));
      if (!codeRequired(e)) setProblem(problemOf(e, Boolean(withCode), t`Couldn't open the conversation.`));
      setPhase(withCode || codeRequired(e) ? 'code' : 'failed');
    }
  };

  const signIn = () => {
    if (code.trim()) sessionStorage.setItem(codeKey(agentId), code.trim());
    const { origin, pathname } = window.location;
    window.location.assign(sdkNavigator.getLoginWithCallbackUrl(`${origin}${pathname}`));
  };

  // Once per page: a second probe would only wake the same box.
  const probed = useRef(false);
  useEffect(() => {
    if (!agentId || linkCode || probed.current) return;
    probed.current = true;
    if (sentCode) {
      sessionStorage.removeItem(codeKey(agentId));
      void join(sentCode);
      return;
    }
    void (async () => {
      try {
        // First without cookies: a code-mode agent answers "code required" whoever is signed in here.
        // Link mode answers "visitor cookie not set" to that, so it is asked again with the cookie.
        try {
          go(await openVisitorSandbox(agentId, undefined, true));
        } catch (anonymous) {
          setJoins(refusalData(anonymous)?.joins === true);
          if (refusalReason(anonymous) === 'sign_in') return await join('');
          if (codeRequired(anonymous) || errorStatus(anonymous) !== 401) throw anonymous;
          go(await openVisitorSandbox(agentId));
        }
        setPhase('opening');
      } catch (e) {
        if (codeRequired(e)) {
          setAskCode(true);
          setPhase('code');
        } else {
          setProblem(problemOf(e, false));
          setPhase('failed');
        }
      }
    })();
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once per page, on the link's id
  }, [agentId]);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const typed = code.trim();
    if (!typed) return;
    setProblem(null);
    setPhase('opening');
    try {
      go(await openVisitorSandbox(agentId, typed));
    } catch (err) {
      if (refusalReason(err) === 'sign_in') {
        setJoins(true);
        return await join(typed);
      }
      setProblem(problemOf(err, true));
      setPhase('code');
    }
  };

  const opening = phase === 'opening' || phase === 'probing';
  return (
    <div className="flex min-h-screen flex-col bg-background">
      <RuntimeStrip />
      <div className="flex flex-1 items-center justify-center p-6">
        <div className="w-full max-w-md rounded-lg border border-border p-5 text-start" data-testid="open-pc-panel">
          <p className="text-sm font-medium" data-testid="open-pc-title">
            {name || (joins ? <Trans>Talk to this agent</Trans> : <Trans>Open your sandbox</Trans>)}
          </p>
          {joins !== null && (
            <p className="mt-1 text-xs text-muted-foreground" data-testid="open-pc-what">
              {joins ? (
                <Trans>A conversation with this agent, in your Flowpad account.</Trans>
              ) : (
                <Trans>A sandbox of your own, ready in about a minute.</Trans>
              )}
            </p>
          )}

          {phase === 'sign-in' && (
            <Button className="mt-4 w-full" onClick={signIn} data-testid="open-pc-sign-in">
              <Trans>Sign in to continue</Trans>
            </Button>
          )}

          {askCode && phase !== 'sign-in' && (
            <form className="mt-4 flex flex-col gap-2" onSubmit={(e) => void submit(e)} data-testid="open-pc-form">
              <label htmlFor="open-pc-code" className="text-xs font-medium">
                <Trans>Invite code</Trans>
              </label>
              <Input
                id="open-pc-code"
                value={code}
                onChange={(e) => setCode(e.target.value)}
                placeholder="XXXX-XXXX"
                autoComplete="off"
                autoFocus
                disabled={opening}
                className="font-mono"
                data-testid="open-pc-code"
              />
              <Button type="submit" disabled={opening || !code.trim()} data-testid="open-pc-open">
                {opening ? (
                  <>
                    <Loader2 className="me-1.5 h-4 w-4 animate-spin" />
                    <Trans>Opening…</Trans>
                  </>
                ) : (
                  <Trans>Open</Trans>
                )}
              </Button>
              <p className="text-xs text-muted-foreground">
                {joins ? (
                  <Trans>Each code lets one person in.</Trans>
                ) : (
                  <Trans>No sign-in. The same code always opens the same sandbox.</Trans>
                )}
              </p>
            </form>
          )}

          {!askCode && opening && (
            <p className="mt-4 flex items-center gap-2 text-sm" data-testid="open-pc-opening">
              <Loader2 className="h-4 w-4 animate-spin" />
              <Trans>Opening…</Trans>
            </p>
          )}

          {problem && (
            <p
              className="mt-4 rounded-md border border-destructive/40 bg-destructive/10 px-3 py-2 text-xs"
              role="alert"
              data-testid="open-pc-error"
            >
              {problem}
            </p>
          )}
        </div>
      </div>
    </div>
  );
}
