import { AgenticProcess, FlowData, FlowElementTypes, SessionStatus, WorkerStatus, dataManager } from '@sdk';
import { describe, expect, it, vi } from 'vitest';

const PROCESS_ID = '00000000-0000-4000-8000-0000000000e1';
const SECOND_PROCESS_ID = '00000000-0000-4000-8000-0000000000e2';
const THIRD_PROCESS_ID = '00000000-0000-4000-8000-0000000000e3';

function frame(elementType: string, content: string, attributes: Record<string, string> = {}): FlowData {
  const item = new FlowData(elementType, content, {
    'element-type': elementType,
    'data-type': 'text',
    t: '2026-07-14T04:27:00.000Z',
    ...attributes,
  });
  item.markReady();
  return item;
}

class WireUpdateProcess extends AgenticProcess {
  /** The wire carries the saved status; ``busy`` rides along as ``status === working``. */
  applyWireUpdate(data: { busy?: boolean; worker_status?: WorkerStatus; status?: string }): void {
    this.onEntityUpdate(data.status && data.busy === undefined ? { ...data, busy: data.status === SessionStatus.WORKING } : data);
  }
}

describe('AgenticProcess.output terminal delivery', () => {
  it('settles completion from the actual prompt response stream', async () => {
    const process = new WireUpdateProcess({ id: PROCESS_ID, pty_mode: false });
    process.applyWireUpdate({ busy: true, worker_status: WorkerStatus.COMPLETE });
    const body = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(new TextEncoder().encode(
          '<chat role="assistant" data-type="string">3</chat><end data-type="string"></end>',
        ));
        controller.close();
      },
    });
    const transport = vi.spyOn(dataManager, 'callAction').mockResolvedValue({ body });
    try {
      await process.prompt('Seven minus four?');
      process.applyWireUpdate({ busy: false, worker_status: WorkerStatus.COMPLETE });
      expect(process.completed).toBe(true);
      await process.waitForComplete();
      expect(process.flowDataStream.items.some((item) => item.content === '3')).toBe(true);
    } finally {
      transport.mockRestore();
    }
  });

  it('drains frames queued before COMPLETE while the consumer is paused', async () => {
    const process = new AgenticProcess({ id: PROCESS_ID, pty_mode: false });
    const iterator = process.output();

    const firstPending = iterator.next();
    await Promise.resolve();
    process.emit('flow_data', frame(FlowElementTypes.STATUS, 'working'));
    expect((await firstPending).value?.content).toBe('working');

    const secondPending = iterator.next();
    await Promise.resolve();
    process.emit('flow_data', frame(FlowElementTypes.STATUS, 'settling'));
    process._handleComplete();
    process.emit('flow_data', frame(FlowElementTypes.CHAT, 'Hola'));

    expect((await secondPending).value?.content).toBe('settling');
    expect((await iterator.next()).value?.content).toBe('Hola');
    expect(await iterator.next()).toMatchObject({ done: true });
  });

  it('waits for the busy-to-idle edge when raw COMPLETE precedes terminal chat', async () => {
    const process = new WireUpdateProcess({ id: SECOND_PROCESS_ID, pty_mode: false });
    const iterator = process.output();

    const chatPending = iterator.next();
    await Promise.resolve();

    process.applyWireUpdate({ busy: true, worker_status: WorkerStatus.COMPLETE });
    expect(process.completed).toBe(false);

    process.handleFlowData(frame(FlowElementTypes.CHAT, 'Hola'));
    expect((await chatPending).value?.content).toBe('Hola');

    const completionPending = iterator.next();
    await Promise.resolve();
    process.handleFlowData(frame(FlowElementTypes.END, ''));
    process.applyWireUpdate({ busy: false, worker_status: WorkerStatus.COMPLETE });

    expect(process.completed).toBe(true);
    expect((await completionPending).value?.elementType).toBe(FlowElementTypes.END);
    expect(await iterator.next()).toMatchObject({ done: true });
  });

  it('settles a headless crash from this turn\'s ERROR/END frames despite stale raw COMPLETE', async () => {
    const process = new WireUpdateProcess({
      id: THIRD_PROCESS_ID,
      pty_mode: false,
      busy: false,
      worker_status: WorkerStatus.COMPLETE,
    });
    process.applyWireUpdate({ busy: true, worker_status: WorkerStatus.COMPLETE });
    const iterator = process.output();
    const outputPending = iterator.next();
    const stepIterator = process.step();
    const stepPending = stepIterator.next();
    await Promise.resolve();
    const waitPending = process.wait();

    process.handleFlowData(frame(FlowElementTypes.STATUS, 'killed', { subtype: 'exit-error' }));
    process.handleFlowData(frame(FlowElementTypes.END, ''));
    process.applyWireUpdate({ busy: false, worker_status: WorkerStatus.COMPLETE });

    await expect(waitPending).rejects.toThrow('killed');
    expect(process.completed).toBe(true);
    expect((await outputPending).value?.content).toBe('killed');
    expect((await stepPending).value?.content).toBe('killed');
    expect((await iterator.next()).value?.elementType).toBe(FlowElementTypes.END);
    expect((await stepIterator.next()).value?.elementType).toBe(FlowElementTypes.END);
    expect(await iterator.next()).toMatchObject({ done: true });
    expect(await stepIterator.next()).toMatchObject({ done: true });
  });

  it('captures live frames that arrive while existing output is being yielded', async () => {
    const process = new AgenticProcess({ id: '00000000-0000-4000-8000-0000000000e4', pty_mode: true });
    process.handleFlowData(frame(FlowElementTypes.STATUS, 'existing-1'));
    process.handleFlowData(frame(FlowElementTypes.STATUS, 'existing-2'));
    const iterator = process.output();

    expect((await iterator.next()).value?.content).toBe('existing-1');
    process.emit('flow_data', frame(FlowElementTypes.CHAT, 'live'));
    expect((await iterator.next()).value?.content).toBe('existing-2');
    expect((await iterator.next()).value?.content).toBe('live');
    process._handleComplete();
    expect(await iterator.next()).toMatchObject({ done: true });
  });

  it('does not infer PTY completion from a non-terminal busy-to-idle edge', () => {
    const process = new WireUpdateProcess({
      id: THIRD_PROCESS_ID,
      pty_mode: true,
      busy: true,
      worker_status: WorkerStatus.WORKING,
    });

    process.applyWireUpdate({ busy: false, worker_status: WorkerStatus.WORKING });

    expect(process.completed).toBe(false);
    expect(process.error).toBeNull();
  });

  it('emits a fresh completion for each sequential PTY executeInstruction turn', async () => {
    const process = new WireUpdateProcess({
      id: '00000000-0000-4000-8000-0000000000e7',
      pty_mode: true,
      busy: false,
      worker_status: WorkerStatus.INITIALIZING,
    });
    const callAction = vi.spyOn(dataManager, 'callAction').mockResolvedValue({} as never);
    let completions = 0;
    process.on('complete', () => completions++);

    try {
      await process.executeInstruction('turn one', { sync: false });
      process.applyWireUpdate({ status: SessionStatus.WORKING });
      process.applyWireUpdate({ status: SessionStatus.READY_DONE });
      expect(process.completed).toBe(true);

      await process.executeInstruction('turn two', { sync: false });
      expect(process.completed).toBe(false);
      process.applyWireUpdate({ status: SessionStatus.WORKING });
      process.applyWireUpdate({ status: SessionStatus.READY_DONE });

      expect(process.completed).toBe(true);
      expect(completions).toBe(2);
    } finally {
      callAction.mockRestore();
    }
  });

  it('settles a PTY turn the backend reports late: worker status first, the saved status alone after, never working', async () => {
    const process = new WireUpdateProcess({
      id: '00000000-0000-4000-8000-0000000000e8',
      pty_mode: true,
      busy: false,
      status: SessionStatus.READY,
      worker_status: WorkerStatus.INITIALIZING,
    });
    const callAction = vi.spyOn(dataManager, 'callAction').mockResolvedValue({} as never);

    try {
      await process.executeInstruction('write a file', { sync: false });
      process.applyWireUpdate({ worker_status: WorkerStatus.COMPLETE });
      expect(process.completed).toBe(false);
      process.applyWireUpdate({ status: SessionStatus.READY_DONE });

      expect(process.completed).toBe(true);
      expect(process.error).toBeNull();
    } finally {
      callAction.mockRestore();
    }
  });

  it.each(['error.turn', 'error.turn.timeout'])(
    'settles a live PTY %s terminal transition as an error',
    (status) => {
      const process = new WireUpdateProcess({
        id: '00000000-0000-4000-8000-0000000000e5',
        pty_mode: true,
        busy: true,
        status: SessionStatus.WORKING,
      });

      process.applyWireUpdate({ status });

      expect(process.completed).toBe(true);
      expect(process.error).not.toBeNull();
    },
  );

  it('applies a combined failed/busy/error entity update atomically', () => {
    const process = new WireUpdateProcess({
      id: '00000000-0000-4000-8000-0000000000e6',
      pty_mode: false,
      busy: false,
      worker_status: WorkerStatus.WORKING,
    });
    let errors = 0;
    process.on('error', () => errors++);

    process.applyWireUpdate({
      status: SessionStatus.ERROR_CRASHED,
      busy: true,
      worker_status: WorkerStatus.ERROR,
    });
    process.applyWireUpdate({ busy: false, worker_status: WorkerStatus.ERROR });

    expect(process.error?.message).toContain('lifecycle status');
    expect(errors).toBe(1);
  });

  it.each([
    ['error.turn', 'Process error'],
    [SessionStatus.READY_INTERRUPTED, 'Process was terminated'],
    ['error.turn.timeout', 'Process timed out'],
  ])('rejects wait() for an already-idle %s process', async (status, message) => {
    const process = new AgenticProcess({
      id: THIRD_PROCESS_ID,
      pty_mode: false,
      busy: false,
      status,
    });

    await expect(process.wait()).rejects.toThrow(message);
    await expect(process.waitForComplete()).rejects.toThrow(message);
  });
});

describe('AgenticProcess.executeInstruction reads the turn\'s answer', () => {
  it('a turn the backend could not take throws instead of waiting for a completion that never comes', async () => {
    // `execute` answers a turn it could not take as a 200 carrying NOT_YET (only
    // `busy` is a 409). Reading only a THROWN call as "not taken" made a sync
    // execute wait forever for a turn that was never started.
    const process = new WireUpdateProcess({
      id: '00000000-0000-4000-8000-0000000000f1',
      pty_mode: true,
      busy: false,
      worker_status: WorkerStatus.INITIALIZING,
    });
    const callAction = vi
      .spyOn(dataManager, 'callAction')
      .mockResolvedValue({ exit_code: 1, ran: false, detail: 'the worker could not start' } as never);
    try {
      await expect(process.executeInstruction('go', { sync: true })).rejects.toThrow('the worker could not start');
    } finally {
      callAction.mockRestore();
    }
  });

  it('an accepted turn proceeds as before', async () => {
    const process = new WireUpdateProcess({
      id: '00000000-0000-4000-8000-0000000000f2',
      pty_mode: true,
      busy: false,
      worker_status: WorkerStatus.INITIALIZING,
    });
    const callAction = vi
      .spyOn(dataManager, 'callAction')
      .mockResolvedValue({ exit_code: 0, detail: 'The turn was accepted.' } as never);
    try {
      await expect(process.executeInstruction('go', { sync: false })).resolves.toBeUndefined();
    } finally {
      callAction.mockRestore();
    }
  });
});

describe('AgenticProcess headless turn settlement (multi-client)', () => {
  it('does not settle a fresh pending turn as error from a statusless op while status is FAILED', () => {
    const process = new WireUpdateProcess({
      id: '00000000-0000-4000-8000-0000000000f1',
      pty_mode: false,
      busy: false,
      status: SessionStatus.ERROR_CRASHED,
      worker_status: WorkerStatus.ERROR,
    });
    let errors = 0;
    process.on('error', () => errors++);

    // A fresh turn begins on the busy:true edge (beginTurn → pending),
    // but ``status`` is still the stale FAILED inherited from the prior turn.
    process.applyWireUpdate({ busy: true, worker_status: WorkerStatus.WORKING });
    expect(process.error).toBeNull();

    // A statusless op (name stamp / transcript debounce) observes the stale
    // FAILED status. It must NOT re-settle the fresh pending turn as an error.
    process.applyWireUpdate({ worker_status: WorkerStatus.WORKING });
    expect(errors).toBe(0);
    expect(process.error).toBeNull();
    expect(process.completed).toBe(false);

    // The turn still settles correctly from its own END frame + busy:false.
    process.handleFlowData(frame(FlowElementTypes.END, ''));
    process.applyWireUpdate({ busy: false, worker_status: WorkerStatus.COMPLETE });
    expect(process.completed).toBe(true);
    expect(process.error).toBeNull();
  });

  it('still settles on the real transition into FAILED', () => {
    const process = new WireUpdateProcess({
      id: '00000000-0000-4000-8000-0000000000f2',
      pty_mode: false,
      busy: true,
      status: SessionStatus.READY,
      worker_status: WorkerStatus.WORKING,
    });

    process.applyWireUpdate({ status: SessionStatus.ERROR_CRASHED, busy: false });

    expect(process.completed).toBe(true);
    expect(process.error?.message).toContain('lifecycle status');
  });

  it('settles a passive client (entity edges only, no FlowData) from the saved status on the working→ready.done edge', () => {
    const process = new WireUpdateProcess({
      id: '00000000-0000-4000-8000-0000000000f3',
      pty_mode: false,
      busy: false,
      worker_status: WorkerStatus.INITIALIZING,
    });

    // Fresh turn: the busy:true edge begins a pending headless turn locally.
    process.applyWireUpdate({ status: SessionStatus.WORKING });
    expect(process.completed).toBe(false);

    // Turn ends. This client never received any FlowData (no END frame), so it
    // must settle from the saved status instead of hanging forever.
    process.applyWireUpdate({ status: SessionStatus.READY_DONE });
    expect(process.completed).toBe(true);
    expect(process.error).toBeNull();
  });

  it('settles a passive client as error from a turn-error status', () => {
    const process = new WireUpdateProcess({
      id: '00000000-0000-4000-8000-0000000000f4',
      pty_mode: false,
      busy: false,
      worker_status: WorkerStatus.INITIALIZING,
    });

    process.applyWireUpdate({ status: SessionStatus.WORKING });
    process.applyWireUpdate({ status: 'error.turn' });

    expect(process.completed).toBe(true);
    expect(process.error).not.toBeNull();
  });

  it('keeps a streaming client pending on busy:false until its own END frame despite terminal worker_status', () => {
    const process = new WireUpdateProcess({
      id: '00000000-0000-4000-8000-0000000000f5',
      pty_mode: false,
      busy: false,
      worker_status: WorkerStatus.INITIALIZING,
    });

    process.applyWireUpdate({ busy: true, worker_status: WorkerStatus.WORKING });
    // Streaming: a content frame for this turn arrives; END has NOT yet.
    process.handleFlowData(frame(FlowElementTypes.CHAT, 'partial'));

    // busy:false arrives before END, with a raw-terminal (possibly stale)
    // worker_status. The streaming client must keep waiting for its own END.
    process.applyWireUpdate({ busy: false, worker_status: WorkerStatus.COMPLETE });
    expect(process.completed).toBe(false);

    // END frame is the authoritative terminator — now it settles.
    process.handleFlowData(frame(FlowElementTypes.END, ''));
    expect(process.completed).toBe(true);
    expect(process.error).toBeNull();
  });
});
