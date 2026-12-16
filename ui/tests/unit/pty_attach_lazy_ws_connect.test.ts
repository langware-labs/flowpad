/**
 * Under two-phase SDK init (`initSdk()`), the WebSocket connects lazily on
 * first need. `PtyConnection.attach()` must ensure `ConnectionManager` is
 * connected via `waitForConnected()` before sending `callActionOverWS`,
 * otherwise `shell.attachPty()` fails with
 * "WebSocket not connected. Cannot call action over WebSocket."
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { ActionInfo } from '../../../ts_sdk/src/models';
import { dataManager } from '../../../ts_sdk/src/APIEntity';
import { ConnectionManager } from '../../../ts_sdk/src/websocket';
import { dataContext } from '../../../ts_sdk/src/FlowSync/context';
import { PtyConnection, bindPtyConnectionRuntime } from '../../../ts_sdk/src/services/shell/ptyConnection';

describe('PtyConnection lazy WebSocket connect on attach', () => {
  const events: string[] = [];
  let connected = false;
  let waitForConnectedMock: ReturnType<typeof vi.fn>;
  let callActionOverWSMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    events.length = 0;
    connected = false;
    dataContext.connection = null;

    waitForConnectedMock = vi.fn(async () => {
      events.push('ws:waitForConnected');
      connected = true;
    });
    callActionOverWSMock = vi.fn(async (action: { subpath: string }) => {
      events.push(`ws:${action.subpath}:connected=${connected}`);
      if (!connected) {
        throw new Error('WebSocket not connected. Cannot call action over WebSocket.');
      }
      return { status: 'attached' };
    });

    const fakeCM = {
      getInstance: () => ({
        id: 'conn-lazy-1',
        get connected() {
          return connected;
        },
        waitForConnected: waitForConnectedMock,
        on: () => {},
        off: () => {},
      }),
    };

    bindPtyConnectionRuntime({
      ActionInfo,
      dataManager: { callActionOverWS: callActionOverWSMock } as any,
      ConnectionManager: fakeCM as any,
    });
  });

  afterEach(() => {
    dataContext.connection = null;
    bindPtyConnectionRuntime({ ActionInfo, dataManager, ConnectionManager });
  });

  it('connects ConnectionManager before calling attach over WS when disconnected', async () => {
    const pc = new PtyConnection('shell-lazy', 'node-1');
    await pc.attach('shell-lazy');

    expect(waitForConnectedMock).toHaveBeenCalledTimes(1);
    expect(events).toEqual(['ws:waitForConnected', 'ws:attach:connected=true']);
    expect(pc.attached).toBe(true);
  });

  it('does not call waitForConnected() when ConnectionManager is already connected', async () => {
    connected = true;
    const pc = new PtyConnection('shell-already', 'node-1');
    await pc.attach('shell-already');

    expect(waitForConnectedMock).not.toHaveBeenCalled();
    expect(events).toEqual(['ws:attach:connected=true']);
    expect(pc.attached).toBe(true);
  });
});
