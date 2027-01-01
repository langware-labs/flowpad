/**
 * The one start behind every button that starts a worker (`context-worker.ts`): it asks for a project only when the
 * backend has none, opens the session it is answered, and starts one at a time.
 */
import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AgenticProcess, Conversation, TypeId, dataManager } from '@sdk';

const h = vi.hoisted(() => ({ open: vi.fn(async (id: string) => ({ id })), error: vi.fn() }));
vi.mock('@src/navigation/useDockNavigation', () => ({
  useDockNavigation: () => ({ navigation: { openShellProcess: h.open } }),
}));
vi.mock('@src/notifications', () => ({ notify: { error: h.error } }));

import { useProjectQuestion } from '@src/components/workers/ask-project';
import { useStartWorker } from '@src/components/workers/context-worker';

const ITEM = new TypeId(Conversation.type, '550e8400-e29b-41d4-a716-446655440003');
const STARTED = { status: 'started', process_id: 'p1' };
const ASK = { status: 'needs_project', sender_project_id: 'theirs', sender_project_name: 'Their app' };

let answers: unknown[];
const sent: Record<string, unknown>[] = [];
beforeEach(() => {
  answers = [];
  sent.length = 0;
  vi.spyOn(dataManager, 'callAction').mockImplementation((async (action: { bodyParameters: Record<string, unknown> }) => {
    sent.push(action.bodyParameters);
    const answer = answers.shift();
    if (answer instanceof Error) throw answer;
    return answer;
  }) as never);
});
afterEach(() => {
  cleanup();
  vi.clearAllMocks();
});

const begin = (what = {}) => {
  const { result } = renderHook(() => useStartWorker());
  const go = () => result.current.start(ITEM, { worker: 'codex', prompt: () => 'Read it', ...what });
  return { result, go };
};
const asked = () => vi.waitUntil(() => useProjectQuestion.getState().asked);

describe('the click', () => {
  it('starts one session for two clicks, and opens it', async () => {
    answers = [STARTED, STARTED];
    const { go } = begin();
    await act(() => Promise.all([go(), go()]));
    expect(sent).toEqual([expect.objectContaining({ prompt: 'Read it', worker: 'codex' })]);
    expect(h.open).toHaveBeenCalledExactlyOnceWith('p1');
  });

  it('sends the prompt to the session it already has, when asked to', async () => {
    const promptOrEnqueue = vi.fn(async () => undefined);
    vi.spyOn(AgenticProcess, 'getById').mockResolvedValue({ promptOrEnqueue } as never);
    answers = [{ status: 'exists', process_id: 'p0' }, { status: 'exists', process_id: 'p0' }];
    const { go } = begin();
    await act(go);
    expect(promptOrEnqueue).not.toHaveBeenCalled();
    await act(begin({ whenOpen: 'send' }).go);
    expect(promptOrEnqueue).toHaveBeenCalledExactlyOnceWith('Read it');
    expect(h.open).toHaveBeenCalledWith('p0');
  });

  it('says why it could not start, and can be clicked again', async () => {
    answers = [new Error('no worker'), STARTED];
    const { go } = begin();
    await act(go);
    expect(h.error).toHaveBeenCalledOnce();
    await act(go);
    expect(h.open).toHaveBeenCalledWith('p1');
  });
});

describe('with no project', () => {
  it.each([{ project_id: 'mine' }, { skip_project: true as const }])('runs again with the answer: %o', async (choice) => {
    answers = [ASK, STARTED];
    const { go } = begin();
    await act(async () => {
      const done = go();
      const question = (await asked())!;
      expect(question).toMatchObject({ from: ASK, canSkip: true });
      question.answer(choice);
      question.answer(null); // the picker closes itself after a pick
      await done;
    });
    expect(sent[1]).toMatchObject({ prompt: 'Read it', ...choice });
    expect(h.open).toHaveBeenCalledExactlyOnceWith('p1');
  });

  it('starts nothing when the question is closed', async () => {
    answers = [ASK];
    const { go, result } = begin({ canSkip: false });
    await act(async () => {
      const done = go();
      const question = (await asked())!;
      expect(question.canSkip).toBe(false);
      question.answer(null);
      await done;
    });
    expect(sent).toHaveLength(1);
    expect(h.open).not.toHaveBeenCalled();
    expect(h.error).not.toHaveBeenCalled();
    expect(result.current.starting).toBe(false);
  });
});
