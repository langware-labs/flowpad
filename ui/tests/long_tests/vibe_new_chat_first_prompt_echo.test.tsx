/**
 * FLOWPAD-2417 — "+ New" mid-turn: the new chat's first prompt never shows.
 *
 * In a vibe chat, clicking "+ New" while the current chat's turn is still
 * streaming, then sending a prompt in the new chat, showed only "Working" — no
 * bubble for what the user just typed. "+ New" rebinds the SAME panel to the new
 * chat, and the panel's in-flight send was panel-wide: the previous chat's
 * `prompt()` was still streaming, so the new chat's first send was routed to the
 * queue (`enqueue`), and only `prompt()` echoes the user's message.
 *
 * No mocks: the real `EntityExecutionPanel` and its real composer, two real
 * headless claude chats on the FLOW_INSTANCE backend. Turn A is held open by a
 * real `sleep` in its worker — that IS the window the bug needs. The rebind is
 * what the vibe host does on "+ New": the panel's `initialProcessId` moves to
 * the new chat.
 *
 * Backend = FLOW_INSTANCE. Spawns two real workers.
 */
import React from 'react';
import { MemoryRouter } from 'react-router';
import { AgenticProcess, ComputeNode, ProcessKind, TypeId, WorkerModelTier, dataContext } from '@sdk';
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest';
import { EntityExecutionPanel } from '@src/components/entity-execution-panel';
import { apiTestSetup, getTestSignupInfo } from '../utils/test-utils';

// jsdom lacks the browser APIs the chat pane mounts; the same inert stubs as `react/reactSetup.ts`.
class InertObserver {
  observe() {}
  unobserve() {}
  disconnect() {}
  takeRecords() {
    return [];
  }
}
globalThis.ResizeObserver ??= InertObserver as unknown as typeof ResizeObserver;
globalThis.IntersectionObserver ??= InertObserver as unknown as typeof IntersectionObserver;
Element.prototype.scrollTo ??= () => {};
Element.prototype.scrollIntoView ??= () => {};

const BOOT_MS = 60_000;
/** The echo is ingested before the prompt request goes out — no backend round trip. */
const ECHO_MS = 2_000;

function Pane({ target, processId }: { target: string; processId: string }) {
  return (
    <MemoryRouter>
      <EntityExecutionPanel target={target} processType={ProcessKind.Chat} dense initialProcessId={processId} />
    </MemoryRouter>
  );
}

/** Type into the panel's composer and press Enter, as the user does. */
async function send(text: string): Promise<void> {
  const input = screen.getByTestId('entity-execution-input');
  fireEvent.change(input, { target: { value: text } });
  await act(async () => {
    fireEvent.keyDown(input, { key: 'Enter' });
  });
}

describe('vibe "+ New" while the previous chat is still streaming', () => {
  const started: AgenticProcess[] = [];

  // Node 24's fetch refuses jsdom's AbortSignal ("Expected signal … to be an instance of
  // AbortSignal"), and every `prompt()` passes one. Drop the signal at the fetch boundary;
  // nothing here aborts a request.
  const realFetch = globalThis.fetch;

  beforeAll(async () => {
    globalThis.fetch = ((input: RequestInfo | URL, init?: RequestInit) =>
      realFetch(input, init?.signal ? { ...init, signal: undefined } : init)) as typeof fetch;
    await apiTestSetup(getTestSignupInfo());
  }, 60_000);

  afterAll(async () => {
    cleanup();
    for (const process of started) await process.stop().catch(() => undefined);
    globalThis.fetch = realFetch;
  });

  it("shows the new chat's first prompt", async () => {
    const cn = dataContext.computeNode as ComputeNode;
    expect(cn, 'compute node from apiTestSetup').toBeTruthy();
    const newChat = async (): Promise<AgenticProcess> => {
      const process = await cn.createProcess(
        {
          workerType: 'claude_code',
          model: WorkerModelTier.SM,
          permissionMode: 'bypassPermissions',
          outputFormat: 'stream-json',
        },
        { pty_mode: false, visible: false },
      );
      started.push(process);
      return process;
    };
    const chatA = await newChat();
    const chatB = await newChat();
    const target = new TypeId(AgenticProcess.type, chatA.id).toString();
    const stamp = chatB.id.replace(/-/g, '').slice(0, 6).toUpperCase();
    const promptA = `Run the bash command sleep 30, then reply with only A${stamp}.`;
    const promptB = `Reply with only B${stamp}.`;

    const view = render(<Pane target={target} processId={chatA.id} />);
    await vi.waitFor(() => expect(screen.getByTestId('entity-execution-input')).toBeTruthy(), { timeout: BOOT_MS });
    await send(promptA);
    await vi.waitFor(() => expect(screen.getByText(promptA)).toBeTruthy(), { timeout: ECHO_MS });
    // Turn A streams for as long as its `sleep` runs.
    await vi.waitFor(() => expect(chatA.isPrompting).toBe(true), { timeout: BOOT_MS });

    // "+ New": the host rebinds the panel to the fresh chat.
    view.rerender(<Pane target={target} processId={chatB.id} />);
    await vi.waitFor(() => expect(screen.queryByText(promptA)).toBeNull(), { timeout: BOOT_MS });

    await send(promptB);
    expect(chatA.isPrompting, 'turn A must still be streaming when B is sent').toBe(true);
    await vi.waitFor(() => expect(screen.getByText(promptB)).toBeTruthy(), { timeout: ECHO_MS });
  });
});
