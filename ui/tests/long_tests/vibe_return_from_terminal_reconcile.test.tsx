/**
 * Returning to the chat from the terminal must show the turn the terminal produced.
 *
 * Reported symptom: start a session in Vibe, send a message; switch to the
 * terminal and send another there; come back to the chat — the terminal's message
 * and its answer are simply not in the chat, and stay missing.
 *
 * Vibe is a layout: coming back to it keeps the session on its terminal (the
 * workspace's left pane). The chat returns when Chat is picked there — a request
 * to the session — and that is the moment the transcript is reconciled.
 *
 * The surfaces are two TRANSPORTS of one session (same session_id, one
 * transcript). Vibe renders `flowDataStream`, which is fed by `prompt()` for a
 * turn this client sent and by `observeTurn()` for one it is watching — neither
 * covers a turn that ran to completion while the Vibe pane was off screen. The
 * only thing that can recover it is a transcript reconcile
 * (`loadHistory({ force: true })`) when the surface comes back.
 *
 * Entry point is the real one: `useProcessSurface` (mounted once above every
 * layout, `SessionTransportSync`) reporting what the screen states — the Terminal
 * tab's `?viewMode=` dock URL, or a workspace, which states none — and the pick
 * the session's switch makes there (`askSessionTransport`). The rendered node is
 * what the Vibe chat pane renders: `useAgenticProcessStream` items, plus the
 * mount-time `loadHistory()` the panel issues.
 *
 * No mocks: one real claude worker, a real headless→PTY `switchMode` and a real
 * PTY→headless one on the way back (FLOWPAD-2105), and the
 * second turn delivered to the PTY through `submit()` — which does NOT stream
 * back to this client, exactly like a human typing into the xterm. Backend
 * ground truth for "the terminal turn really happened" is `get-history`, not a
 * UI heuristic.
 *
 * Backend = FLOW_INSTANCE. Spawns one real worker.
 */
import React, { useEffect } from 'react';
import { MemoryRouter, Route, Routes } from 'react-router';
import {
  AgenticProcess,
  ComputeNode,
  GRAPH_API_PREFIX,
  WorkerMode,
  WorkerModelTier,
  apiClient,
  dataContext,
  acceptsPrompt,
} from '@sdk';
import { act, cleanup, render, screen } from '@testing-library/react';
import { afterAll, beforeAll, describe, expect, it, onTestFinished, vi } from 'vitest';
import {
  askSessionTransport,
  useProcessSurface,
} from '@src/components/terminal/interactive-terminal/use-process-surface';
import { useAgenticProcessStream } from '@src/hooks/use-agentic-process-stream';
import { apiTestSetup, getTestSignupInfo } from '../utils/test-utils';
import { seedClaudeLaunchAnswers } from './_claude_launch_seed';

const BOOT_MS = 60_000;
const TURN_MS = 90_000;
/** Generous room for the ONE async reconcile the return is allowed to make. */
const RECONCILE_MS = 20_000;

/**
 * The session's surface, reduced to the two things that decide what the user
 * sees: the transport report made for the session on screen (`workspace`: the
 * Vibe workspace, which states no transport), and the stream + mount-time
 * history load `EntityExecutionPanel` renders the chat from.
 */
function VibeSurface({ process, workspace }: { process: AgenticProcess | null; workspace: boolean }) {
  useProcessSurface({ process, workspace: workspace ? null : undefined });
  const items = useAgenticProcessStream(process);
  useEffect(() => {
    void process?.loadHistory().catch(() => undefined);
  }, [process]);
  return <div data-testid="vibe-chat">{items.map((item) => item.content ?? '').join('\n')}</div>;
}

describe('vibe ⇄ terminal — the terminal turn is there when Vibe comes back', () => {
  let ap: AgenticProcess | null = null;

  beforeAll(async () => {
    await apiTestSetup(getTestSignupInfo());
  }, 60_000);

  afterAll(async () => {
    cleanup();
    try {
      await ap?.stop();
    } catch {
      /* best-effort */
    }
  });

  it(
    'shows the message typed in the terminal after switching back to vibe',
    async () => {
      const cn = dataContext.computeNode as ComputeNode;
      expect(cn, 'compute node from apiTestSetup').toBeTruthy();

      // A Vibe session is born headless — the PTY only appears when the user
      // asks for the terminal (that is the switch under test).
      ap = await cn.createProcess(
        { workerType: 'claude_code', model: WorkerModelTier.SM, permissionMode: 'bypassPermissions' },
        {
          pty_mode: false,
          visible: false,
          launchPrompt: 'You are a counter. When asked, reply with ONLY the exact token you are given.',
        },
      );
      await vi.waitFor(() => expect(ap!.session_id).toBeTruthy(), { timeout: BOOT_MS, interval: 500 });

      const stamp = ap.id.replace(/-/g, '').slice(0, 6).toUpperCase();
      const VIBE_TOKEN = `VIBE${stamp}END`;
      const TERM_TOKEN = `TERM${stamp}END`;
      const say = (token: string) => `Reply with ONLY this exact token and nothing else: ${token}`;

      /** Mount the session at a dock URL carrying `?viewMode=<mode>` — what the
       *  footer ViewToggle navigates to, and what swaps the surface on screen. */
      const openAt = (mode: string) =>
        render(
          <MemoryRouter initialEntries={[`/dock/shell/agentic_process-${ap!.id}?viewMode=${mode}`]}>
            <Routes>
              <Route path="/dock/:viewType/*" element={<VibeSurface process={ap} workspace={mode === 'vibe'} />} />
            </Routes>
          </MemoryRouter>,
        );
      const chatText = () => screen.getByTestId('vibe-chat').textContent ?? '';

      // ── 1. A first turn, then open Vibe on it. The pane fills itself from the
      //      transcript on mount (`EntityExecutionPanel`'s loadHistory), which
      //      also latches `_historyLoaded` — the latch that makes every later
      //      plain load a no-op, and the reason a remount cannot self-heal.
      await ap.submit(say(VIBE_TOKEN));
      const entityUrl = `${GRAPH_API_PREFIX}/${AgenticProcess.type}/${ap.id}`;
      const historyUrl = `${entityUrl}/get-history`;
      const historyItems = async (): Promise<any[]> => {
        const res: any = await apiClient.get(historyUrl).catch(() => null);
        return Array.isArray(res?.history) ? res.history : [];
      };
      const transcript = async (): Promise<string> => JSON.stringify(await historyItems());
      const assistantTranscript = async (): Promise<string> =>
        JSON.stringify(
          (await historyItems()).filter(
            (item: any) => item?.attributes?.['element-type'] !== 'user-message' && item?.attributes?.role !== 'user',
          ),
        );
      const transcriptHas = async (token: string) => expect(await assistantTranscript()).toContain(token);
      /** Same ground truth for whether the user prompt left the composer, as a predicate a retry can branch on. */
      const inTranscript = async (token: string): Promise<boolean> => (await transcript()).includes(token);
      const waitTurnIdle = async () =>
        vi.waitFor(
          async () => {
            const row: any = await apiClient.get(entityUrl).catch(() => null);
            expect(row?.busy, `turn not busy (status=${row?.status} worker=${row?.worker_status})`).toBe(false);
            expect(acceptsPrompt(row), `turn idle (status=${row?.status} worker=${row?.worker_status})`).toBe(true);
          },
          { timeout: TURN_MS, interval: 1_000 },
        );
      await vi.waitFor(() => transcriptHas(VIBE_TOKEN), { timeout: TURN_MS, interval: 2_000 });
      await waitTurnIdle();
      // The terminal opens a PTY in the session's own folder (its project's, set by the first turn):
      // answer Claude's trust prompt there as the person would.
      const { workdir } = await apiClient.get<{ workdir: string }>(entityUrl);
      onTestFinished(seedClaudeLaunchAnswers({ trustFolders: [workdir] }));

      const vibeView = openAt('vibe');
      await vi.waitFor(() => expect(chatText()).toContain(VIBE_TOKEN), { timeout: RECONCILE_MS, interval: 250 });

      // ── 2. Switch to the terminal. The Vibe surface leaves the screen and the
      //      terminal surface takes over — a real headless→PTY transport switch.
      vibeView.unmount();
      const termView = openAt('advanced');
      // Backend ground truth, not a UI heuristic: the transport really is a PTY
      // and the resumed worker is back at its prompt. (Also the proof that the
      // surface reached the reconciler at all — nothing else flips pty_mode.)
      await vi.waitFor(
        async () => {
          const row: any = await apiClient.get(entityUrl).catch(() => null);
          expect(row?.pty_mode, 'switched to the PTY transport').toBe(true);
          expect(acceptsPrompt(row), `PTY ready (status=${row?.status} worker=${row?.worker_status})`).toBe(true);
        },
        { timeout: BOOT_MS, interval: 1_000 },
      );

      // ── 3. Type the next message in the terminal. `submit()` on a PTY process
      //      goes to the terminal's stdin and streams nothing back here — the
      //      same position a human at the xterm leaves this client in.
      //      Typing at a TUI that has resumed but not finished painting its
      //      input box is silently dropped (the same terminal-input drop
      //      `chat_terminal_switch_stress` documents), so confirm both that the
      //      keystrokes reached the terminal — the PTY echoes what was typed —
      //      AND that the turn actually left the composer, before waiting on it.
      //      This gates the SETUP, not the symptom.
      const shellId: string = String(((await apiClient.get(entityUrl)) as any)?.shell_id ?? '');
      expect(shellId, 'PTY shell bound').toBeTruthy();
      const ptyShows = async (token: string): Promise<boolean> => {
        const stream: any = await apiClient.get(`/shell/${shellId}/pty-stream`).catch(() => null);
        const dec = new TextDecoder('utf-8', { fatal: false });
        const text = (stream?.events ?? [])
          .filter((e: any[]) => e[0] === 'o' && typeof e[1] === 'string')
          .map((e: any[]) => dec.decode(Uint8Array.from(atob(e[1]), (c: string) => c.charCodeAt(0)), { stream: true }))
          .join('');
        return text.includes(token);
      };
      await ap.submit(say(TERM_TOKEN));
      await vi.waitFor(async () => expect(await ptyShows(TERM_TOKEN)).toBe(true), {
        timeout: 20_000,
        interval: 1_000,
      });

      // The echo above proves the KEYSTROKES landed — it cannot prove the turn
      // was SENT, because a terminal echoes what you type whether or not the
      // Enter took. A TUI still painting (`/rc connecting…` in the status bar)
      // swallows exactly that Enter, leaving the message drafted in the
      // composer forever: typed, echoed, never run. Ground truth for "sent" is
      // therefore the transcript, and the repair is a discrete Enter — a bare
      // `submit()` fires whatever is already staged in the input, and is a
      // harmless no-op once the turn is away.
      for (let attempt = 0; attempt < 4 && !(await inTranscript(TERM_TOKEN)); attempt++) {
        await ap.submit();
        await vi.waitFor(async () => expect(await inTranscript(TERM_TOKEN)).toBe(true), {
          timeout: 15_000,
          interval: 1_000,
        }).catch(() => undefined);
      }
      expect(await inTranscript(TERM_TOKEN), 'the terminal turn was submitted, not left in the composer').toBe(true);
      await vi.waitFor(() => transcriptHas(TERM_TOKEN), { timeout: TURN_MS, interval: 2_000 });
      await waitTurnIdle();

      // ── 4. Back to Vibe. It is a layout: the session stays on its terminal.
      termView.unmount();
      openAt('vibe');
      await act(async () => {});
      expect(((await apiClient.get(entityUrl)) as any)?.pty_mode, 'Vibe keeps the PTY').toBe(true);

      // ── 5. Pick Chat inside the workspace (the session switch's Chat segment).
      //      Backend ground truth again, and the proof that the request ran the
      //      →CLI direction: nothing else in the app writes `pty_mode` back to
      //      false — so a session is never latched onto a PTY (FLOWPAD-2105).
      act(() => askSessionTransport(ap!.id, WorkerMode.CLI));
      await vi.waitFor(
        async () => {
          const row: any = await apiClient.get(entityUrl).catch(() => null);
          expect(row?.pty_mode, 'returned to the headless transport').toBe(false);
        },
        { timeout: RECONCILE_MS, interval: 500 },
      );

      // The whole session is one conversation: both turns belong in the chat.
      await vi.waitFor(() => expect(chatText()).toContain(TERM_TOKEN), {
        timeout: RECONCILE_MS,
        interval: 250,
      });
      expect(chatText(), 'the vibe turn is still there too').toContain(VIBE_TOKEN);
    },
    240_000,
  );
});
