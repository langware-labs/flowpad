import { connectionManager, type ConnectionManager } from '../websocket';
import { readAnew } from '../FlowSync/shared-reads';
import { EventBus } from './EventBus';

/** What each listener catches up on when the socket is back. ONE listener on the connection however many a page
 *  has — a page over a dozen datasets or channels is ordinary, and a listener each trips the connection's
 *  listener-count warning. */
const catchUps = new Set<() => void>();
let reconnectHooked = false;
export function onReconnected(connection: ConnectionManager, catchUp: () => void): () => void {
  if (!reconnectHooked) {
    reconnectHooked = true;
    connection.on('on_reconnected', () => {
      readAnew();
      catchUps.forEach((run) => run());
    });
  }
  catchUps.add(catchUp);
  return () => void catchUps.delete(catchUp);
}

/** Call `handler` whenever what `tag` is about must be read again: the backend said so, or the connection came
 *  back (an event missed, or a restarted backend). `target`: only news of that one. Answers how to stop. */
export function onNews(tag: string, handler: () => void, target?: string): () => void {
  const off = EventBus.on(tag, handler, { target });
  const offReconnect = onReconnected(connectionManager, handler);
  return () => {
    off();
    offReconnect();
  };
}
