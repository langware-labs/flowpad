/**
 * Chat ⇄ Terminal mode-switch stress — IN THE BROWSER (one logical session).
 *
 * UI sibling of ../long_tests/chat_terminal_switch_stress.test.ts. That test
 * drives the ENTITY through the SDK; this one drives the REAL UI toggle button
 * in a headless Chromium and proves the switch survives 10 rapid round-trips
 * without the pane desyncing, the session drifting, or the status indicator
 * going stale. It exists to catch the stale-broadcast clobber the SDK
 * desired-value latch fixes (agentic-process.ts `_pendingTransport`): an
 * in-flight entity broadcast carrying the pre-switch
 * `pty_mode` must NOT flip the pane back after the user toggles.
 *
 * Picking Terminal or Chat on the session's switch does TWO things at once: it
 * flips the UI SKIN (chat pane over the PTY ⇄ raw xterm) and the TRANSPORT
 * (`switchMode` → `pty_mode` true⇄false). One live session underneath both.
 *
 * Two clients, one backend (the explicit `SHARE_INST_1`):
 *   • the browser PAGE drives the toggle / types tokens (production path:
 *     click → navigate → useProcessSurface effect → switchMode);
 *   • an SDK realm (`getInstance(INSTANCE)`) creates the watched process and is
 *     the AUTHORITATIVE observer — `loadHistory({force})` re-reads the on-disk
 *     transcript so a token hit means the worker actually took it (not the
 *     optimistic echo), and `workerStatus` is the backend's idle signal.
 *
 * Each iteration toggles the surface, asserts the destination pane mounted +
 * the session_id is unchanged + the status indicator reads idle. Liveness is
 * proven on ALL 10 iterations by driving a unique per-count token turn and
 * asserting it lands as real AGENT output — proof the one session stays usable
 * across the PTY restarts. The driver is transport-specific, because the two
 * transports accept a turn differently (RCA #20):
 *   • PTY iterations → the `prompt` action (`proc.prompt` → `_run_pty_prompt`),
 *     which injects the turn into the (re)started TUI with a submission-confirm
 *     nudge and streams the transcript back as flow_data. Typing raw keystrokes
 *     into the freshly cold-restarted xterm (`proc.submit()` on PTY) drops them
 *     before the TUI accepts input AND emits no flow_data — no turn to observe.
 *   • headless iterations → `proc.submit()` (enqueue+drain streams agent output).
 * The token-landing check matches only non-user entries, since both the prompt
 * action's transcript replay and `proc.prompt()`'s optimistic echo carry the
 * USER turn (which contains the token verbatim) — see `tokenInStream`. A slow
 * turn trips the tight per-step budget — a regression, never something to wait out.
 *
 * Lifecycle is external (like every hub test): the caller launches the named
 * pair and exports the canonical hub environment before this suite runs:
 *   cd ui && FLOWPAD_HUB_URL=<cycle-hub-url> \
 *     npx vitest run --project hub chat_terminal_switch_stress.ui
 */
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import type { Browser } from 'playwright';
import { launchBrowser, openInstancePage, realConsoleErrors, resetConsoleErrors, type InstancePage } from './_browser';
import { HUB_INST_1 as INSTANCE, getInstance, instanceAvailable, type ResolvedInstance } from './_instances';
import { hubAvailable } from './_hub';
import { trackTypeId } from '../_cleanup';
import { seedClaudeLaunchAnswers } from '../long_tests/_claude_launch_seed';

const COUNT_TARGET = 10;
// Per-step budgets are the real guards (NOT the it() envelope). A correlation-ID
// acknowledgement on the small model must be fast; a slow turn is a regression.
const BOOT_BUDGET_MS = 60_000; // PTY spawn/teardown + worker reaches awaiting-input
const TURN_BUDGET_MS = 10_000; // counter budget: token must land in 10s
const SWITCH_BUDGET_MS = 30_000; // toggle disabled (switching/mid-turn) → re-enabled

// Chat status-indicator labels that mean "the agent is waiting for you" (idle).
// Mirrors status-labels.ts; the non-idle labels are Thinking/Using tool/etc.
// `Closed` is what a session reads right after its PTY ended for the chat.
const IDLE_STATUS = new Set(['Idle', 'Complete', 'Interrupted', 'Closed']);

describe('chat⇄terminal switch stress in the browser — one session, 10 iterations', () => {
  let browser: Browser | null = null;
  let inst: ResolvedInstance | null = null;
  let page: InstancePage | null = null;
  let proc: any = null;
  let unwatch: (() => Promise<void>) | null = null;
  let restoreClaudeSetup: (() => void) | undefined;
  let available = false;

  beforeAll(async () => {
    if (!(await hubAvailable()).ok || !instanceAvailable(INSTANCE)) {
      console.warn(`[skip] hub or instance '${INSTANCE}' not up — launch via scripts/instance_ctl.sh`);
      return;
    }
    available = true;
    browser = await launchBrowser();

    // SDK realm (authoritative observer + process factory) bound to instance 1.
    inst = await getInstance(INSTANCE);
    const cn = await inst.sdk.ComputeNode.getById('@local');
    expect(cn, `no @local compute node on ${INSTANCE}`).toBeTruthy();

    // Run the worker in an OUT-OF-REPO tmpdir: a worker writing under the checkout
    // trips the instance backend's file-watch and destabilises it mid-run.
    const { mkdtempSync, realpathSync } = await import('node:fs');
    const os = await import('node:os');
    const nodePath = await import('node:path');
    const workdir = realpathSync.native(mkdtempSync(nodePath.join(os.tmpdir(), 'flowpad-switch-')));
    // Claude's launch prompts are the person's to answer: unanswered, a terminal session stops on the first one, and
    // the next prompt is typed into its menu.
    restoreClaudeSetup = seedClaudeLaunchAnswers({
      trustFolders: [workdir],
      onboarding: true,
      bypass: true,
      dismissAutoModeSuggestions: true,
    });

    // Production START path: visible auto-start opens a live PTY and seeds the
    // launch prompt that mints the session_id. The process boots in TERMINAL
    // (pty_mode=true); the selected instance is Advanced so the dock shows the xterm,
    // and iteration 1's toggle is the first chat switch. `visible:false` would
    // never drain the launch prompt (no auto-start) → no session; that mismatch
    // was the original boot flake.
    proc = await cn!.createProcess(
      {
        workerType: 'claude_code',
        model: inst.sdk.WorkerModelTier.SM, // → haiku, resolved backend-side
        permissionMode: 'bypassPermissions',
        workdir,
      },
      {
        pty_mode: true,
        visible: true,
        watchProcess: true,
        launchPrompt:
          'Help validate a software chat transport. For each diagnostic request, acknowledge its correlation ID in your response.',
      },
    );
    expect(proc?.id, 'process created').toBeTruthy();
    trackTypeId('agentic_process', proc.id); // hub _setup.ts afterEach purges it
    unwatch = proc.watch ? await proc.watch() : null;
    await waitFor(() => !!proc.session_id, BOOT_BUDGET_MS, 'session_id on first boot');

    // Open the dock through the PRODUCTION nav path. A raw `goto` to the dock URL
    // redirects to the active-project scope (the projectless test process isn't
    // shown there) — `openShellProcess` resolves the process + opens its tab
    // correctly, which is also what a real click does. Pin Advanced explicitly:
    // long-lived cycle instances retain the user's last view mode, and Vibe
    // intentionally renders a different process surface without this toggle.
    page = await openInstancePage(browser, INSTANCE);
    await page.page.evaluate(
      (id) => (window as any).navigation.openShellProcess(id, { viewMode: 'advanced' }),
      proc.id as string,
    );
    const processPointer = `agentic_process-${proc.id as string}`;
    try {
      // `openShellProcess` starts React Router navigation but does not await its
      // loader. The rail switch is not tied to this process's panel, so
      // destination readiness must be certified by the URL-owned active panel
      // for this exact process. Reuse the existing setup cap unchanged.
      await page.page
        .locator(
          `[data-testid="terminal-panel"][data-active="true"]` +
            `[data-session-id="${processPointer}"][data-pty-mode="true"]`,
        )
        .waitFor({ state: 'visible', timeout: 20_000 });
      const committedUrl = new URL(page.page.url());
      expect(committedUrl.pathname).toContain(`/dock/shell/${processPointer}`);
      expect(committedUrl.searchParams.get('viewMode')).toBe('advanced');
    } catch (error) {
      const diagnostics = await page.page.evaluate(() => ({
        url: window.location.href,
        testIds: Array.from(document.querySelectorAll<HTMLElement>('[data-testid]'))
          .map((el) => el.dataset.testid)
          .filter(Boolean),
        text: document.body.innerText.replace(/\s+/g, ' ').slice(0, 800),
      }));
      throw new Error(
        `target terminal panel did not render: ${JSON.stringify(diagnostics)}; ` +
          `console=${JSON.stringify(realConsoleErrors(page.consoleErrors))}`,
        { cause: error },
      );
    }
    await waitToggleEnabled(); // worker idle after the seeded turn
    resetConsoleErrors(page); // drop boot/navigation noise before the measured loop
  }, 120_000);

  afterAll(async () => {
    try {
      await unwatch?.();
    } catch {
      /* best-effort */
    }
    try {
      await proc?.stop?.();
    } catch {
      /* best-effort */
    }
    // The process row + asset_ref are purged by the hub _setup.ts afterEach
    // (trackTypeId above); no hand-rolled DELETE needed here.
    await browser?.close().catch(() => undefined);
    restoreClaudeSetup?.();
  });

  /** Poll a sync predicate against the live (watched) SDK proc. */
  async function waitFor(pred: () => boolean, budgetMs: number, label: string): Promise<void> {
    const end = Date.now() + budgetMs;
    for (;;) {
      if (pred()) return;
      if (Date.now() > end) {
        throw new Error(`${label}: status=${proc?.status} worker=${proc?.workerStatus} pty=${proc?.pty_mode}`);
      }
      await page!.page.waitForTimeout(300);
    }
  }

  /** Read the switch's presence and rendered chat surface in one
   *  round-trip. The starting overlay has a switch of its own, removed when the
   *  session opens, so only the ready panel's switch counts. Transport
   *  readiness/completion come from the watched process, because the URL-first
   *  switch intentionally owns no worker lifecycle state. */
  async function readToggle(): Promise<{ present: boolean; ptyMode: boolean | null }> {
    return page!.page.evaluate(
      (processPointer) => {
        const el = Array.from(
          document.querySelectorAll<HTMLElement>('[data-testid="terminal-panel"][data-active="true"]'),
        ).find((candidate) => candidate.dataset.sessionId === processPointer);
        const rawPtyMode = el?.getAttribute('data-pty-mode');
        return {
          present:
            !!el &&
            el.querySelector('[data-testid="terminal-panel-starting"]') === null &&
            el.querySelector('[data-testid="session-runs-as-switch"]') !== null,
          ptyMode: rawPtyMode === 'true' ? true : rawPtyMode === 'false' ? false : null,
        };
      },
      `agentic_process-${proc.id as string}`,
    );
  }

  /** Wait inside the existing switch budget until the selector is mounted and
   *  the authoritative watched process is ready for a lifecycle transition. */
  async function waitToggleEnabled(): Promise<void> {
    const end = Date.now() + SWITCH_BUDGET_MS;
    for (;;) {
      const t = await readToggle().catch(() => null);
      if (t?.present && t.ptyMode !== null && inst!.sdk.acceptsPrompt(proc)) return;
      if (Date.now() > end) {
        throw new Error(
          `toggle never became ready — toggle=${JSON.stringify(t)} ` +
            `backend=${proc?.status}/${proc?.workerStatus} pty=${proc?.pty_mode}`,
        );
      }
      await page!.page.waitForTimeout(250);
    }
  }

  /** The browser's live `process.pty_mode` (the TRANSPORT) from the active panel —
   *  true = interactive PTY, false = headless. This is the authoritative switch
   *  signal, held stable by the SDK desired-value latch, so we key the test on it
   *  rather than the chat SKIN (`data-chat-active`), whose `chatOverride`
   *  preference has an intermittent re-render race under rapid toggling. */
  async function currentPty(): Promise<boolean | null> {
    const v = await page!.page
      .locator(
        `[data-testid="terminal-panel"][data-active="true"]` +
          `[data-session-id="agentic_process-${proc.id as string}"]`,
      )
      .getAttribute('data-pty-mode')
      .catch(() => null);
    return v === 'true' ? true : v === 'false' ? false : null;
  }

  /** Drive the transport to `targetPty` via one real directional mode click,
   *  then spend the existing switch budget observing the authoritative live
   *  `pty_mode`. URL navigation owns the mode commit and `useProcessSurface`
   *  owns the asynchronous worker reconcile, so rapid re-clicks would only
   *  enqueue duplicate navigations before the first commit. */
  async function switchTransportTo(targetPty: boolean): Promise<void> {
    await waitToggleEnabled();
    // Clicking the segment already lit is a no-op.
    // A real click finds the button again if React replaces it; a scripted el.click()
    // on a removed button does nothing. The click spends the same switch budget.
    const end = Date.now() + SWITCH_BUDGET_MS;
    await page!.page
      .locator('[data-testid="terminal-panel"][data-active="true"]')
      .getByTestId(targetPty ? 'session-surface-terminal' : 'session-surface-chat')
      .click({ timeout: SWITCH_BUDGET_MS });
    while (Date.now() < end) {
      const browserPty = await currentPty();
      const expectedMode = targetPty ? 'advanced' : 'standard';
      const urlMode = new URL(page!.page.url()).searchParams.get('viewMode');
      // Reconciliation is BIDIRECTIONAL again since FLOWPAD-2105: the surface
      // owns the transport on both sides, so standard must land the session on
      // `pty_mode=false` just as advanced lands it on true. It was
      // one-directional between bf9b51706 and this, and asserting only
      // `browserPty !== null` on the standard leg is what let the latch hide —
      // that check passes on a session still sitting on a live PTY.
      const surfaceOk = targetPty
        ? browserPty === true && proc.pty_mode === true
        : browserPty === false && proc.pty_mode === false;
      if (surfaceOk && urlMode === expectedMode && inst!.sdk.acceptsPrompt(proc)) return;
      await page!.page.waitForTimeout(150);
    }
    const uiState = await page!.page.evaluate(() => ({
      url: `${window.location.pathname}${window.location.search}`,
      view: document.documentElement.getAttribute('data-view'),
      lit:
        document
          .querySelector('[data-testid="terminal-panel"][data-active="true"] [role="radio"][aria-checked="true"]')
          ?.getAttribute('data-testid') ?? null,
    }));
    throw new Error(
      `transport never reached pty=${targetPty} — pty=${await currentPty()} ` +
        `ui=${JSON.stringify(uiState)} backend=${proc?.status}/${proc?.workerStatus} sdkPty=${proc?.pty_mode}`,
    );
  }

  /** Console errors attributable to the switch, excluding generic transport noise. */
  function switchErrors(): string[] {
    return realConsoleErrors(page!.consoleErrors).filter((e) => !e.includes('Failed to fetch'));
  }

  /** Has `token` landed as REAL AGENT output? The SDK realm proc is WATCHED, so
   *  the backend-recorded turn streams into `flowDataStream` over WS — plus, on
   *  PTY iterations, the `prompt` action's own streamed transcript flows in via
   *  `proc.prompt()` (see the liveness step). We match only NON-user entries
   *  (`role !== 'user'`): both the `prompt` action's transcript poll AND
   *  `proc.prompt()`'s optimistic user echo replay the USER turn — which contains
   *  the token verbatim (it's the instruction) — so an unfiltered match would
   *  false-positive on the prompt itself, never proving the agent replied. SubAgent
   *  output is tagged `role: 'assistant'` (or carries no role on the headless
   *  print-stream); the user turn is tagged `role: 'user'` on both sides.
   *  We do NOT `loadHistory({force})` on every poll — a full transcript re-read
   *  every 400ms hammered the single-process backend and starved the PTY switches
   *  (the cause of the mid-run "toggle never re-enabled" wedge). Tokens are unique
   *  per count, so a stale item can't false-positive. */
  function tokenInStream(token: string): boolean {
    return proc.flowDataStream.items.some(
      (entry: any) => (entry.attributes?.role ?? '') !== 'user' && (entry.content ?? '').includes(token),
    );
  }
  /** One authoritative on-disk re-read — the WS-miss fallback, used at most once
   *  per turn (not in the hot poll loop). */
  async function tokenLandedForce(token: string): Promise<boolean> {
    await proc.loadHistory({ force: true }).catch(() => undefined);
    return tokenInStream(token);
  }

  it('toggles transport 10× via the real button — one session, status idle, every turn lands', async () => {
    expect(available, `instance '${INSTANCE}' + hub must be up`).toBe(true);
    const p = page!.page;
    const run = `${Date.now().toString(36)}${Math.floor(Math.random() * 1e6).toString(36)}`.toUpperCase();
    const tokenFor = (n: number) => `MARK${run}C${n}END`;

    const sessionId: string = proc.session_id;
    expect(sessionId, 'session_id assigned on first boot').toBeTruthy();

    const chatPane = p.getByTestId('simple-chat-pane');
    const activePanel = p.locator('[data-testid="terminal-panel"][data-active="true"]');
    const xterm = activePanel.locator('.xterm');

    const perCount: Array<{
      count: number;
      transport: 'pty' | 'headless';
      skinMatched: boolean; // did the skin follow transport? asserted in the aggregate below
      tokenSeen: boolean;
      sessionStable: boolean;
      statusIdle: boolean;
    }> = [];

    // Alternate the TRANSPORT each iteration, starting from the opposite of where
    // we boot. `pty_mode` is the authoritative switch axis (held by the latch);
    // the chat SKIN is a separate rendering with a known reactivity race, so we
    // key control flow on the transport, not the skin.
    const bootPty = await currentPty();
    if (bootPty === null) throw new Error('active process panel lost before the measured loop');
    expect(bootPty, 'process boots in PTY transport').toBe(true);
    let targetPty = !bootPty;

    for (let count = 1; count <= COUNT_TARGET; count++, targetPty = !targetPty) {
      // 1) TOGGLE the transport via the real UI button.
      await switchTransportTo(targetPty);
      const onPty = targetPty; // true = interactive PTY, false = headless chat

      // 2) ONE logical session across every toggle + PTY restart. Live SDK state
      //    is authoritative; the in-DOM worker-session attr must agree (the latch
      //    keeps it from being clobbered by a stale broadcast).
      expect(proc.session_id, `session stable after toggle ${count}`).toBe(sessionId);
      const domSession = await activePanel.getAttribute('data-worker-session-id').catch(() => null);
      if (domSession) expect(domSession, 'DOM worker-session matches backend').toBe(sessionId);

      // 3) STATUS is idle on the authoritative watched process.
      const statusIdle = inst!.sdk.acceptsPrompt(proc);

      // 4) SKIN follows transport: headless ⇒ chat pane; PTY ⇒ a mounted xterm.
      //    Checking only that chat is hidden is insufficient: a mode round trip
      //    can otherwise leave the whole content area blank while pty_mode=true.
      const expectedSurface = onPty ? xterm : chatPane;
      const skinMatched = await expectedSurface
        .waitFor({ state: 'visible', timeout: 4_000 })
        .then(() => true)
        .catch(() => false);
      // The status element belongs to the chat skin, not to the transport
      // attribute. Only inspect it after the existing skin gate proves the
      // composer is mounted; absence must never be laundered into an empty
      // status label.
      if (!onPty && skinMatched) {
        const statusText = await p.getByTestId('simple-chat-status').textContent();
        expect(
          IDLE_STATUS.has((statusText ?? '').trim()),
          `chat status idle at count ${count} (was "${statusText ?? ''}")`,
        ).toBe(true);
      }

      // 5) LIVENESS — the one session is usable after the switch. Drive a token
      //    turn on the CURRENT transport and see it land as REAL agent output in
      //    the shared transcript. The transport dictates the driver:
      //      • PTY  → the `prompt` action (`proc.prompt` → `_run_pty_prompt`): it
      //        INJECTS the turn into the (re)started TUI with a submission-confirm
      //        nudge AND streams the transcript back as flow_data. `proc.submit()`
      //        here would type raw keystrokes into the freshly cold-restarted PTY
      //        (they drop before it accepts input) and its PTY path emits no
      //        flow_data at all — so no turn, nothing to observe (RCA #20).
      //      • headless → `proc.submit()` (enqueue+drain streams the print-mode
      //        agent output) — already the right channel there.
      //    Not awaited before the poll: the streaming turn ingests concurrently,
      //    so the tight TURN_BUDGET still governs "the token must land fast" — a
      //    slow turn is a regression, never waited out.
      const token = tokenFor(count);
      const promptText =
        `This is an end-to-end software transport diagnostic. ` + `Briefly confirm receipt of correlation ID ${token}.`;
      const turnPromise = (onPty ? proc.prompt(promptText) : proc.submit(promptText)).catch(() => undefined);
      let tokenSeen = false;
      const turnEnd = Date.now() + TURN_BUDGET_MS;
      while (Date.now() < turnEnd) {
        if (tokenInStream(token)) {
          tokenSeen = true;
          break;
        }
        await p.waitForTimeout(400);
      }
      if (!tokenSeen) tokenSeen = await tokenLandedForce(token); // one WS-miss fallback
      await turnPromise; // let the streaming turn settle before the next toggle
      await waitToggleEnabled(); // turn complete (worker back to idle) before next toggle

      // 6) Console must stay clean across the switch + turn.
      expect(switchErrors(), `switch-relevant console errors at count ${count}`).toEqual([]);
      resetConsoleErrors(page!);

      perCount.push({
        count,
        transport: onPty ? 'pty' : 'headless',
        skinMatched,
        tokenSeen,
        sessionStable: proc.session_id === sessionId,
        statusIdle,
      });

      console.log(
        `• count ${String(count).padStart(2)}  transport=${(onPty ? 'pty' : 'headless').padEnd(8)}` +
          `  skin=${skinMatched ? 'ok ' : 'LAG'}  token=${tokenSeen ? 'OK ' : 'MISS'}` +
          `  session=${proc.session_id === sessionId ? 'same' : 'CHANGED'}  status=${proc.workerStatus}`,
      );
    }

    // ── Assert. ───────────────────────────────────────────────────────────
    const drift = perCount.filter((r) => !r.sessionStable);
    // Both transports genuinely exercised across the 10 toggles.
    expect(perCount.filter((r) => r.transport === 'pty').length).toBeGreaterThan(0);
    expect(perCount.filter((r) => r.transport === 'headless').length).toBeGreaterThan(0);
    // The whole point: one logical session survived every toggle + PTY restart.
    expect(drift, 'session_id changed on some iteration').toEqual([]);
    // The status indicator agreed the agent was idle before each toggle.
    expect(
      perCount.every((r) => r.statusIdle),
      'worker not idle before some toggle',
    ).toBe(true);
    // Every settled transport must expose its usable surface; pty=true with no
    // xterm is a blank-terminal regression, not an acceptable skin lag.
    expect(
      perCount.every((r) => r.skinMatched),
      'surface did not follow some transport switch',
    ).toBe(true);
    // Every turn produced real agent output — the one session stayed live through
    // every switch, via the transport-appropriate driver (PTY: prompt action,
    // headless: submit) and asserted as non-user (agent) output.
    expect(
      perCount.every((r) => r.tokenSeen === true),
      'some turn produced no agent output across the switches',
    ).toBe(true);
  }, 300_000);
});
