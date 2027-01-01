import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AgenticProcess, WorkerMode, dataManager, type IAgenticProcess } from '@sdk';

/**
 * `open` and `switch-mode` start or end a session's worker, so one session sends
 * them one at a time: a second call waits for the first to answer.
 */
describe('AgenticProcess — open and switch-mode never overlap', () => {
  const shell = {
    type: 'shell',
    id: '00000000-0000-4000-8000-000000000002',
    attachPty: vi.fn().mockResolvedValue(undefined),
  };
  const opened = { shell_id: shell.id, pty_id: `pty-${shell.id}`, session_id: 's', status: 'running', shell };
  let sent: string[];
  let answer: Array<{ ok: () => void; fail: (error: Error) => void }>;

  beforeEach(() => {
    sent = [];
    answer = [];
    vi.spyOn(dataManager, 'callAction').mockImplementation((info: { name: string }) => {
      sent.push(info.name);
      return new Promise((resolve, reject) => answer.push({ ok: () => resolve(opened), fail: reject })) as never;
    });
    vi.spyOn(dataManager, 'updateEntityFromJson').mockReturnValue(shell as never);
    vi.spyOn(dataManager, 'getByTypeId').mockResolvedValue(shell as never);
    vi.spyOn(dataManager, 'notifyEntityChanged').mockImplementation(() => {});
  });
  afterEach(() => vi.restoreAllMocks());

  const session = () =>
    new AgenticProcess({ id: '00000000-0000-4000-8000-000000000001', pty_mode: true } as IAgenticProcess);
  const settle = () => new Promise((resolve) => setTimeout(resolve, 0));

  it('a call that is alone is sent at once', () => {
    void session().switchMode(WorkerMode.CLI);
    expect(sent).toEqual(['switch-mode']);
  });

  it('an open asked for during a switch waits for the switch, and the reverse', async () => {
    const proc = session();
    const switched = proc.switchMode(WorkerMode.CLI);
    void proc.start({ visible: true });
    void proc.switchMode(WorkerMode.Interactive);
    await settle();
    expect(sent).toEqual(['switch-mode']);
    answer[0].ok();
    await switched;
    await settle();
    expect(sent).toEqual(['switch-mode', 'open']);
    answer[1].ok();
    await settle();
    expect(sent).toEqual(['switch-mode', 'open', 'switch-mode']);
  });

  it('a refused call keeps its own error and does not hold up the next', async () => {
    const proc = session();
    const refused = proc.switchMode(WorkerMode.CLI);
    const next = proc.start({ visible: true });
    answer[0].fail(new Error('refused'));
    await expect(refused).rejects.toThrow('refused');
    await settle();
    expect(sent).toEqual(['switch-mode', 'open']);
    answer[1].ok();
    await expect(next).resolves.toBeDefined();
  });
});
