/**
 * Under two-phase SDK init (`initSdk()`), the WebSocket connects lazily on
 * first need. `PtyConnection.attach()` must ensure `ConnectionManager` is
 * connected via `waitForConnected()` before sending `callActionOverWS`,
 * otherwise `shell.attachPty()` fails with
 * "WebSocket not connected. Cannot call action over WebSocket."
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

const ws = vi.hoisted(() => ({
  connected: false,
  waitForConnected: vi.fn<() => Promise<void>>(),
  callActionOverWS: vi.fn<(action: { subpath: string }) => Promise<{ status: string }>>(),
}));

vi.mock('../../../ts_sdk/src/APIEntity', () => ({
  dataManager: { callActionOverWS: ws.callActionOverWS },
}));

vi.mock('../../../ts_sdk/src/websocket', () => ({
  ConnectionManager: {
    getInstance: () => ({
      id: 'conn-lazy-1',
      get connected() {
        return ws.connected;
      },
      waitForConnected: ws.waitForConnected,
      on: () => {},
      off: () => {},
    }),
  },
}));

import { dataContext } from '../../../ts_sdk/src/FlowSync/context';
import { PtyConnection } from '../../../ts_sdk/src/services/shell/ptyConnection';

describe('PtyConnection lazy WebSocket connect on attach', () => {
  const events: string[] = [];

  beforeEach(() => {
    events.length = 0;
    ws.connected = false;
    dataContext.connection = null;

    ws.waitForConnected.mockReset().mockImplementation(async () => {
      events.push('ws:waitForConnected');
      ws.connected = true;
    });
    ws.callActionOverWS.mockReset().mockImplementation(async (action) => {
      events.push(`ws:${action.subpath}:connected=${ws.connected}`);
      if (!ws.connected) {
        throw new Error('WebSocket not connected. Cannot call action over WebSocket.');
      }
      return { status: 'attached' };
    });
  });

  afterEach(() => {
    dataContext.connection = null;
  });

  it('connects ConnectionManager before calling attach over WS when disconnected', async () => {
    const pc = new PtyConnection('shell-lazy', 'node-1');
    await pc.attach('shell-lazy');

    expect(ws.waitForConnected).toHaveBeenCalledTimes(1);
    expect(events).toEqual(['ws:waitForConnected', 'ws:attach:connected=true']);
    expect(pc.attached).toBe(true);
  });

  it('does not call waitForConnected() when ConnectionManager is already connected', async () => {
    ws.connected = true;
    const pc = new PtyConnection('shell-already', 'node-1');
    await pc.attach('shell-already');

    expect(ws.waitForConnected).not.toHaveBeenCalled();
    expect(events).toEqual(['ws:attach:connected=true']);
    expect(pc.attached).toBe(true);
  });
});
