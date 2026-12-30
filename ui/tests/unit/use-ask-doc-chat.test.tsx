/** A prompt about the document on screen goes to the chat beside it; a document in no Vibe enters it first. */
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { renderHook } from '@testing-library/react';
import { AgenticProcess, dataContext } from '@sdk';

const { at, enterVibe } = vi.hoisted(() => ({ at: { dock: null as unknown }, enterVibe: vi.fn() }));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { enterVibe }, currentDock: at.dock }),
}));
vi.mock('@src/notifications', () => ({ notify: { error: vi.fn() } }));

import { useAskDocChat } from '@src/components/assets/editor/use-ask-doc-chat';
import { DockPointer } from '@src/navigation/DockPointer';
import { notify } from '@src/notifications';

const CHAT = '550e8400-e29b-41d4-a716-446655440001';
const doc = DockPointer.forFile('/repo/docs/tags.md');
const steps: string[] = [];
const step = <T,>(name: string, answer: T) => (steps.push(name), Promise.resolve(answer));
const save = vi.fn(() => step('save', undefined));
const ask = (dock: DockPointer) => {
  at.dock = dock;
  return renderHook(() => useAskDocChat('/repo/docs/tags.md', save)).result.current;
};

beforeEach(() => {
  steps.length = 0;
  vi.spyOn(dataContext, 'caps', 'get').mockReturnValue({ ...dataContext.caps, terminals: true });
  vi.spyOn(AgenticProcess, 'getById').mockImplementation((id) =>
    Promise.resolve({ promptOrEnqueue: (text: string) => step(`${id}: ${text}`, undefined) } as never),
  );
  enterVibe.mockImplementation(() => step('enter Vibe', CHAT));
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.clearAllMocks();
});

const SENT = `${CHAT}: Check it.\nThe document: /repo/docs/tags.md`;

it('saves, enters Vibe, and sends to the chat it opened', async () => {
  await ask(doc)!('Check it.');
  expect(enterVibe).toHaveBeenCalledWith({ doc });
  expect(steps).toEqual(['save', 'enter Vibe', SENT]);
});

it('in Vibe already, sends to that chat', async () => {
  await ask(doc.nestedInVibe(`agentic_process-${CHAT}`))!('Check it.');
  expect(steps).toEqual(['save', SENT]);
});

it('sends nothing when Vibe did not open, or the edits could not be saved', async () => {
  enterVibe.mockResolvedValueOnce(null);
  await ask(doc)!('Check it.');
  expect(steps).toEqual(['save']);

  save.mockRejectedValueOnce(new Error('not saved'));
  await ask(doc)!('Check it.');
  expect(enterVibe).toHaveBeenCalledTimes(1);
  expect(notify.error).toHaveBeenCalledWith(expect.objectContaining({ message: 'not saved' }));
});

it('is not offered where no session can run', () => {
  vi.spyOn(dataContext, 'caps', 'get').mockReturnValue({ ...dataContext.caps, terminals: false });
  expect(ask(doc)).toBeUndefined();
});
