/**
 * What the token source screens share: the question a stopped assistant asks, the wizard that answers
 * it, and the message each paused chat is waiting to send once it is answered.
 */
import { useEffect } from 'react';
import { create } from 'zustand';

import { createOverlayStore } from '@src/store/create-overlay-store';

/** Who the answer is for. */
export interface SourceAsk {
  /** Capability kind of the assistant, e.g. `harness.claude.cli`. */
  kind: string;
  /** The project the answer covers; absent: the active one. */
  projectId?: string;
  /** The session that stopped; its waiting message is sent once a source is picked. */
  processId?: string;
  /** What was refused when no session exists yet (a new chat): run again instead. */
  retry?: () => Promise<unknown>;
  /** Why it stopped, an `LLMSourceRefusal`. */
  code?: string;
}

export type WizardStep = 'pick' | 'signin' | 'key' | 'budget';

const askStore = createOverlayStore<SourceAsk>();
export const useAskStore = askStore.useStore;
export const askForSource = askStore.open;
export const closeAsk = askStore.close;

const wizardStore = createOverlayStore<SourceAsk & { step?: WizardStep }>();
export const useWizardStore = wizardStore.useStore;
export const openTokenSourceWizard = wizardStore.open;
export const closeWizard = wizardStore.close;

interface WaitingMessage {
  /** The refused turn; a new refusal waits again. */
  turn: string;
  /** The assistant's own sentence, which may say until when. */
  said: string;
  send: () => Promise<unknown>;
}

interface PausedChats {
  /** Chats on screen in this window, by process id. */
  open: Record<string, number>;
  waiting: Record<string, WaitingMessage>;
}

export const usePausedChats = create<PausedChats>(() => ({ open: {}, waiting: {} }));

/** This window shows the session: as a mounted chat, or as the terminal in its address. */
export const isOpenHere = (processId: string): boolean =>
  !!usePausedChats.getState().open[processId] || window.location.pathname.includes(processId);

export function useChatOpenHere(processId: string): void {
  useEffect(() => {
    const count = (by: number) =>
      usePausedChats.setState(({ open }) => ({ open: { ...open, [processId]: (open[processId] ?? 0) + by } }));
    count(1);
    return () => count(-1);
  }, [processId]);
}

export function setWaiting(processId: string, message: WaitingMessage | null): void {
  usePausedChats.setState(({ waiting }) => {
    const rest = { ...waiting };
    if (message) rest[processId] = message;
    else delete rest[processId];
    return { waiting: rest };
  });
}

/** Send what was held back, ONCE: it leaves the list before it is sent, and returns only if it was refused. */
export async function continueAfterChoice(ask: Pick<SourceAsk, 'processId' | 'retry'>): Promise<void> {
  if (ask.retry) return void (await ask.retry());
  const message = ask.processId ? usePausedChats.getState().waiting[ask.processId] : undefined;
  if (!ask.processId || !message) return;
  setWaiting(ask.processId, null);
  await message.send().catch((e: unknown) => {
    setWaiting(ask.processId!, message);
    throw e;
  });
}
