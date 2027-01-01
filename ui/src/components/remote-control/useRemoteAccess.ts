import { useCallback, useEffect, useRef, useState } from 'react';
import {
  deviceKey,
  remoteAccess,
  remoteAccessReason,
  unlockFailure,
  type RemoteAccessStatus,
  type UnlockFailure,
} from '@sdk';

/** How often the machine is asked while its state is on screen. It is the authority: the hub's copy is for display. */
const POLL_MS = 5000;

/** Why a machine that was open is locked now, as far as this page saw it. */
export type LockedWhy = 'you' | 'expired' | 'machine';

/** A machine's remote control, as one device sees it. */
export type RemoteAccessView =
  | { state: 'loading' }
  /** The machine is off, or Flowpad is closed on it. */
  | { state: 'disconnected' }
  /** No device was ever added at the machine: there is nothing to unlock. */
  | { state: 'off' }
  /** This device is not on the machine's list. */
  | { state: 'not_approved' }
  /** This device offered itself and waits for Approve at the machine. */
  | { state: 'pending' }
  | { state: 'locked'; why: LockedWhy | null; running: boolean }
  | { state: 'open'; until: string | null };

export interface RemoteAccess {
  view: RemoteAccessView;
  /** This browser's short code — what the machine shows beside it. Null until the key is read. */
  code: string | null;
  /** How the last unlock ended when it did not open the machine; cleared by the next try. */
  failure: UnlockFailure | null;
  busy: boolean;
  refresh: () => Promise<void>;
  /** The machine's challenge, the fingerprint, the device's signature. True when the machine opened. */
  unlock: (hours: number) => Promise<boolean>;
  lock: () => Promise<void>;
  hoursOptions: number[] | null;
}

/** The states that move without this page doing anything: an open window ends, a waiting phone is approved, a
 * locked machine is opened by another device or goes away. `off` and `not_approved` change only at the machine,
 * after which this page is opened again. */
const FOLLOWED: ReadonlySet<RemoteAccessView['state']> = new Set([
  'loading',
  'open',
  'pending',
  'locked',
  'disconnected',
]);

function viewOf(status: RemoteAccessStatus, why: LockedWhy | null): RemoteAccessView {
  // What this device may do comes first: the first phone waits for Approve while the machine still counts no device.
  if (status.device === 'pending') return { state: 'pending' };
  if (status.devices_count === 0) return { state: 'off' };
  // A machine another device opened is not open to this one.
  if (status.device !== 'approved') return { state: 'not_approved' };
  if (status.open) return { state: 'open', until: status.open_until };
  return { state: 'locked', why, running: status.running };
}

/**
 * Follow one machine's remote control from this device (`node` = a compute_node id or typeid; null
 * reads nothing). Asks the machine through the hub on mount, every five seconds while the page is
 * visible, and after each act. A read that fails for another reason than "disconnected" keeps what
 * is shown. `onlyWhileOpen`: a machine that is not open is not asked again (a surface that shows open ones only).
 */
export function useRemoteAccess(node: string | null, onlyWhileOpen = false): RemoteAccess {
  const [status, setStatus] = useState<RemoteAccessStatus | null>(null);
  const [disconnected, setDisconnected] = useState(false);
  const [why, setWhy] = useState<LockedWhy | null>(null);
  const [code, setCode] = useState<string | null>(null);
  const [failure, setFailure] = useState<UnlockFailure | null>(null);
  const [busy, setBusy] = useState(false);
  // What the last answer said, to tell THAT an open machine got locked; and whether the lock was pressed here.
  const last = useRef<RemoteAccessStatus | null>(null);
  const lockedHere = useRef(false);

  const take = useCallback((next: RemoteAccessStatus) => {
    const before = last.current;
    if (next.open) {
      lockedHere.current = false;
      setWhy(null);
    } else if (before?.open) {
      // The machine says how it closed.
      setWhy(lockedHere.current ? 'you' : next.last_off === 'expired' ? 'expired' : 'machine');
    } else if (!before && next.last_off === 'expired') {
      // Found locked on arrival: only the machine knows the time ended.
      setWhy('expired');
    }
    last.current = next;
    setDisconnected(false);
    // An answer that says what is already shown changes nothing: the page is not rendered again.
    setStatus((held) => (held && JSON.stringify(held) === JSON.stringify(next) ? held : next));
  }, []);

  const refresh = useCallback(async () => {
    if (!node) return;
    try {
      const device = await deviceKey().catch(() => null);
      if (device) setCode(device.code);
      take(await remoteAccess.status(node, device?.deviceId));
    } catch (error) {
      if (remoteAccessReason(error) === 'disconnected') setDisconnected(true);
      else console.error('[useRemoteAccess] status read failed', error);
    }
  }, [node, take]);

  useEffect(() => {
    last.current = null;
    lockedHere.current = false;
    setStatus(null);
    setDisconnected(false);
    setWhy(null);
    setFailure(null);
    if (node) void refresh();
  }, [node, refresh]);

  const unlock = useCallback(
    async (hours: number) => {
      if (!node) return false;
      setBusy(true);
      setFailure(null);
      try {
        take(await remoteAccess.unlockWithPasskey(node, hours));
        return true;
      } catch (error) {
        console.error('[useRemoteAccess] unlock failed', error);
        const failed = unlockFailure(error);
        setFailure(failed);
        if (failed === 'disconnected') setDisconnected(true);
        return false;
      } finally {
        setBusy(false);
      }
    },
    [node, take],
  );

  const lock = useCallback(async () => {
    if (!node) return;
    setBusy(true);
    lockedHere.current = true;
    try {
      const device = await deviceKey().catch(() => null);
      take(await remoteAccess.lock(node, device?.deviceId));
    } catch (error) {
      lockedHere.current = false;
      if (remoteAccessReason(error) === 'disconnected') setDisconnected(true);
      else console.error('[useRemoteAccess] lock failed', error);
    } finally {
      setBusy(false);
    }
  }, [node, take]);

  const view: RemoteAccessView = disconnected
    ? { state: 'disconnected' }
    : status
      ? viewOf(status, why)
      : { state: 'loading' };

  const followed = !!node && (onlyWhileOpen ? view.state === 'open' : FOLLOWED.has(view.state));
  useEffect(() => {
    if (!followed) return;
    const id = window.setInterval(() => {
      if (document.visibilityState === 'visible') void refresh();
    }, POLL_MS);
    return () => window.clearInterval(id);
  }, [followed, refresh]);

  return { view, code, failure, busy, refresh, unlock, lock, hoursOptions: status?.hours_options ?? null };
}
