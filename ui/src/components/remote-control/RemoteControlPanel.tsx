import { useCallback, useEffect, useState, useSyncExternalStore } from 'react';
import { Cast, KeyRound, Lock, QrCode, Smartphone, Trash2 } from 'lucide-react';
import { QRCodeSVG } from 'qrcode.react';
import { Trans, useLingui } from '@lingui/react/macro';
import {
  cloudManager,
  decodeAssertion,
  remoteControlService,
  type MachineDevice,
  type RemoteControlDeviceRequest,
  type RemoteControlStatus,
  type RemoteControlUnavailableReason,
} from '@sdk';
import { useAuth } from '@sdk/react/hooks';
import { Button } from '@src/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from '@src/components/ui/dialog';
import { Switch } from '@src/components/ui/switch';
import { useClock } from '@src/hooks/useActivity';
import { errorDetail } from '@src/lib/error-message';
import { hubMachinesUrl } from '@src/lib/hub-page-url';
import { cn } from '@src/lib/utils';
import { ROW_BUTTON } from './UnlockFailureText';

/** How often a machine set up for remote control is read while something shows its state: it is opened and
 * locked from elsewhere (the phone, the time ending). */
const FOLLOW_MS = 5000;

/**
 * This machine's remote-control status: ONE copy for everything that shows it — the top bar and its panel
 * (`useRemoteControl`) and the Machines page (`useRemoteControlStatus`). Held only while something reads it.
 */
const statusListeners = new Set<() => void>();
let sharedStatus: RemoteControlStatus | null = null;
// Only the call started last may write the status: a slow earlier read must not undo a later one.
let latestCall = 0;
let following: number | null = null;

/** The store follows the machine by itself while it is read AND set up: one interval, whoever shows the state. */
function syncFollowing(): void {
  const wanted = statusListeners.size > 0 && !!sharedStatus?.available && !!sharedStatus.locked_node;
  if (wanted && following === null) {
    following = window.setInterval(() => {
      if (document.visibilityState === 'visible') void readRemoteControlStatus();
    }, FOLLOW_MS);
  } else if (!wanted && following !== null) {
    window.clearInterval(following);
    following = null;
  }
}

function subscribeToStatus(listener: () => void): () => void {
  statusListeners.add(listener);
  return () => {
    statusListeners.delete(listener);
    if (statusListeners.size > 0) return;
    // Nobody reads it any more: the next reader starts from nothing, and a call still out writes nothing.
    sharedStatus = null;
    latestCall += 1;
    syncFollowing();
  };
}

const getStatus = (): RemoteControlStatus | null => sharedStatus;

function publishStatus(next: RemoteControlStatus | null): void {
  // An answer that says what is already held changes nothing: its readers are not rendered again.
  const same = !!next && !!sharedStatus && JSON.stringify(next) === JSON.stringify(sharedStatus);
  if (!same) {
    sharedStatus = next;
    for (const listener of statusListeners) listener();
  }
  syncFollowing();
}

/** This machine's remote-control status as last read by anyone on the page; null until first read. */
export function useRemoteControlStatus(): RemoteControlStatus | null {
  return useSyncExternalStore(subscribeToStatus, getStatus, getStatus);
}

const getOwnNode = (): string | null => sharedStatus?.node_typeid ?? null;

/** This machine's own node typeid, for a reader that needs nothing else of the status (it never changes). */
export function useRemoteControlOwnNode(): string | null {
  return useSyncExternalStore(subscribeToStatus, getOwnNode, getOwnNode);
}

/** Read the machine's own state (no hub call) into the shared status. A failed read keeps what is held. */
export async function readRemoteControlStatus(): Promise<void> {
  const mine = ++latestCall;
  try {
    const next = await remoteControlService.status();
    if (mine === latestCall) publishStatus(next);
  } catch (error) {
    console.error('[RemoteControlPanel] status read failed', error);
  }
}

/** How often the machine is read while a phone is being added: the scan and the offer happen elsewhere. */
const ADDING_POLL_MS = 2000;

/** What the panel says once, after a device left the list or was refused. */
export type RemoteControlNotice = { kind: 'denied' } | { kind: 'removed'; label: string };

/** Remote control of this machine, as the panel and the menu row read and change it. */
export interface RemoteControl {
  /** Null until first read. */
  status: RemoteControlStatus | null;
  failed: boolean;
  /** What the machine answered when it refused (its own words), until the next act. */
  refusal: string | null;
  busy: boolean;
  /** The code a phone scans, while "Add a device" is open. */
  scan: RemoteControlDeviceRequest | null;
  notice: RemoteControlNotice | null;
  /** The machine's own state, no hub call. */
  reload: () => Promise<void>;
  /** Add a device: ask the machine for the address to show as a code. */
  addDevice: () => Promise<void>;
  /** Close the code without adding anything. */
  cancelAdd: () => void;
  approve: (device: MachineDevice) => Promise<void>;
  deny: (device: MachineDevice) => Promise<void>;
  removeDevice: (device: MachineDevice) => Promise<void>;
  /** Give the machine the signed answer the hub page handed back (still encoded, as the address carries it). */
  confirm: (encodedAssertion: string) => Promise<void>;
  /** Lock now: off at once. */
  lock: () => Promise<void>;
}

/** Remote control is on: open, or locked with a device that may unlock it. */
export function isArmed(status: RemoteControlStatus): boolean {
  return status.on || (devicesOf(status).approved.length > 0 && status.locked_node !== false);
}

/** The devices on the machine's list (none on a machine that does not report them). */
export function devicesOf(status: RemoteControlStatus | null): {
  approved: MachineDevice[];
  pending: MachineDevice | null;
} {
  const devices = status?.devices ?? [];
  return {
    approved: devices.filter((device) => device.state === 'approved'),
    pending: devices.find((device) => device.state === 'pending') ?? null,
  };
}

/**
 * The state behind the Remote control panel. Reads nothing by itself: the owner says when
 * (`reload`) — except while a phone is being added, when the machine is read every two seconds
 * (the scan and the phone's offer happen on the phone), and at the end of an open window, when it
 * reads once so the bar stops saying "being controlled" the moment the machine locked itself.
 *
 * A device is added in three places: this machine shows a code (`addDevice`), the phone scans it
 * and offers itself on the hub page, and the person approves it here against the same short code.
 */
export function useRemoteControl(): RemoteControl {
  const status = useRemoteControlStatus();
  const [failed, setFailed] = useState(false);
  const [refusal, setRefusal] = useState<string | null>(null);
  const [inFlight, setInFlight] = useState(0);
  const [scan, setScan] = useState<RemoteControlDeviceRequest | null>(null);
  const [notice, setNotice] = useState<RemoteControlNotice | null>(null);

  // One call to the machine: counted while it is out, and said when it failed (`onRefused` says it instead).
  // `onDone` gets the answer of the call started last only.
  const run = useCallback(
    async <T,>(call: () => Promise<T>, onDone?: (result: T) => void, onRefused?: (error: unknown) => void) => {
      const mine = ++latestCall;
      setInFlight((n) => n + 1);
      try {
        const result = await call();
        if (mine === latestCall) {
          onDone?.(result);
          setFailed(false);
        }
      } catch (error) {
        console.error('[RemoteControlPanel] call failed', error);
        if (onRefused) onRefused(error);
        else if (mine === latestCall) setFailed(true);
      } finally {
        setInFlight((n) => n - 1);
      }
    },
    [],
  );

  const reload = useCallback(() => run(() => remoteControlService.status(), publishStatus), [run]);
  // An act at the machine: the last refusal is no longer said, and the Status it answers is the one shown.
  const act = useCallback(
    (call: () => Promise<RemoteControlStatus>, after?: () => void, onRefused?: (error: unknown) => void) => {
      setRefusal(null);
      return run(
        call,
        (next) => {
          after?.();
          publishStatus(next);
        },
        onRefused,
      );
    },
    [run],
  );
  const lock = useCallback(() => act(() => remoteControlService.lock()), [act]);
  const confirm = useCallback(
    (encodedAssertion: string) =>
      // An answer the machine refused (or text that is no answer at all) is said in its own words.
      act(
        async () => remoteControlService.confirm(decodeAssertion(encodedAssertion)),
        undefined,
        (error) => {
          const message = errorDetail(error);
          if (message) setRefusal(message);
          else setFailed(true);
        },
      ),
    [act],
  );

  const addDevice = useCallback(() => {
    setRefusal(null);
    setNotice(null);
    return run(() => remoteControlService.deviceRequest(), setScan);
  }, [run]);
  const cancelAdd = useCallback(() => setScan(null), []);
  const approve = useCallback(
    (device: MachineDevice) =>
      act(
        () => remoteControlService.deviceApprove(device.device_id),
        () => setScan(null),
      ),
    [act],
  );
  const deny = useCallback(
    (device: MachineDevice) =>
      act(
        () => remoteControlService.deviceDeny(device.device_id),
        () => {
          setScan(null);
          setNotice({ kind: 'denied' });
        },
      ),
    [act],
  );
  const removeDevice = useCallback(
    (device: MachineDevice) =>
      act(
        () => remoteControlService.deviceRemove(device.device_id),
        () => setNotice({ kind: 'removed', label: device.label }),
      ),
    [act],
  );

  // While the code is up, or a phone waits for Approve, the next step happens on the phone: follow it.
  const adding = !!scan || !!devicesOf(status).pending;
  useEffect(() => {
    if (!adding) return;
    const id = window.setInterval(() => void readRemoteControlStatus(), ADDING_POLL_MS);
    return () => window.clearInterval(id);
  }, [adding]);

  // The code lives ten minutes: after that it adds nothing, so it is taken down.
  const scanEnds = scan?.expires_at ?? null;
  useEffect(() => {
    if (!scanEnds) return;
    const id = window.setTimeout(() => setScan(null), Math.max(0, Date.parse(scanEnds) - Date.now()));
    return () => window.clearTimeout(id);
  }, [scanEnds]);

  // The window closes by itself at its deadline: read once then, so the bar and the panel follow.
  const openUntil = status?.on ? status.open_until : null;
  useEffect(() => {
    if (!openUntil) return;
    // A second past the deadline: a read that lands a moment early would still answer "on", and nothing reads again.
    const id = window.setTimeout(() => void reload(), Math.max(0, Date.parse(openUntil) - Date.now()) + 1000);
    return () => window.clearTimeout(id);
  }, [openUntil, reload]);

  return {
    status,
    failed,
    refusal,
    busy: inFlight > 0,
    scan,
    notice,
    reload,
    addDevice,
    cancelAdd,
    approve,
    deny,
    removeDevice,
    confirm,
    lock,
  };
}

/** Whole minutes from `now` until `until`, never below zero, and never 0 while any time is left. */
function minutesLeft(until: string, now: number): number {
  const ms = Date.parse(until) - now;
  if (!(ms > 0)) return 0;
  return Math.max(1, Math.floor(ms / 60_000));
}

/**
 * How long remote control stays open: "59 min left", or "2 h 5 min left" above an hour. Ticks by
 * itself, so neither the panel nor the bar re-renders with the clock.
 */
export function RemoteControlTimeLeft({ until }: { until: string }) {
  const { t } = useLingui();
  const running = Date.parse(until) > Date.now();
  const now = useClock(running);
  // Past the deadline the clock is no longer followed, and its last value may be older than the deadline.
  const minutes = running ? minutesLeft(until, now) : 0;
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  return (
    <span className="tabular-nums" data-testid="remote-control-time-left">
      {minutes >= 60 ? t`${hours} h ${rest} min left` : t`${minutes} min left`}
    </span>
  );
}

/** "added just now", "added 5 min ago", "added 3 h ago", "added 2 d ago". */
function AddedAgo({ at }: { at: string | null }) {
  const { t } = useLingui();
  const minutes = at ? Math.floor((Date.now() - Date.parse(at)) / 60_000) : 0;
  const hours = Math.floor(minutes / 60);
  const days = Math.floor(hours / 24);
  const text = !(minutes >= 1)
    ? t`added just now`
    : hours < 1
      ? t`added ${minutes} min ago`
      : days < 1
        ? t`added ${hours} h ago`
        : t`added ${days} d ago`;
  return <span className="ms-1.5 text-muted-foreground">{text}</span>;
}

/** The short code, one character per cell — the same box the phone shows. */
export function DeviceCode({ code, dashed = false }: { code: string; dashed?: boolean }) {
  return (
    <div
      className={cn(
        'flex items-center justify-center gap-3 rounded-md border px-3 py-2 font-mono text-lg font-semibold tracking-widest text-foreground',
        dashed ? 'border-dashed border-border' : 'border-border bg-muted/40',
      )}
      aria-label={code}
      data-testid="remote-control-device-code"
    >
      {code.split('').map((char, i) => (
        <span key={i} aria-hidden>
          {char}
        </span>
      ))}
    </div>
  );
}

/** An address as a code a camera reads: black on white in both themes, its white border growing with it. */
function ScanCode({ url, size, testId }: { url: string; size: number; testId: string }) {
  const { t } = useLingui();
  return (
    <>
      <div className="flex justify-center py-2">
        <div className="rounded-md bg-white" style={{ padding: size / 18 }}>
          <QRCodeSVG
            value={url}
            size={size}
            bgColor="#ffffff"
            fgColor="#000000"
            title={t`Code to scan`}
            data-testid={testId}
            data-url={url}
          />
        </div>
      </div>
      <p className="text-center text-sm font-medium text-foreground">
        <Trans>Scan with your phone</Trans>
      </p>
    </>
  );
}

/**
 * One allowed device: a code that opens this machine on it (`openUrl`, the hub's Machines page, where it is
 * unlocked), and Remove, which asks in the row itself. Cancel takes the bin's place, so a double click removes nothing.
 */
function DeviceRow({
  device,
  openUrl,
  busy,
  onRemove,
}: {
  device: MachineDevice;
  openUrl: string | null;
  busy: boolean;
  onRemove: () => void;
}) {
  const { t } = useLingui();
  const [confirming, setConfirming] = useState(false);
  const icon = <Smartphone className="size-4 shrink-0 text-muted-foreground" aria-hidden />;

  if (confirming) {
    return (
      <div className="flex items-center gap-2 px-1 py-1" data-testid="remote-control-device-confirm">
        {icon}
        <span className="min-w-0 flex-1 truncate text-foreground">
          <Trans>Remove {device.label}?</Trans>
        </span>
        <Button
          size="sm"
          variant="destructive"
          className={ROW_BUTTON}
          onClick={onRemove}
          disabled={busy}
          data-testid="remote-control-device-remove-confirm"
        >
          <Trans>Remove</Trans>
        </Button>
        <Button
          size="sm"
          variant="outline"
          className={ROW_BUTTON}
          onClick={() => setConfirming(false)}
          autoFocus
          data-testid="remote-control-device-remove-cancel"
        >
          <Trans>Cancel</Trans>
        </Button>
      </div>
    );
  }

  const openLabel = t`Open on ${device.label}`;
  const removeLabel = t`Remove ${device.label}`;
  return (
    <div
      className="flex items-center gap-2 px-1 py-1"
      data-testid="remote-control-device-row"
      data-device-id={device.device_id}
    >
      {icon}
      <span className="min-w-0 flex-1 truncate text-foreground">
        {device.label}
        {device.kind && device.kind !== device.label && (
          <span className="ms-1.5 text-muted-foreground" data-testid="remote-control-device-kind">
            {device.kind} ·
          </span>
        )}
        <AddedAgo at={device.added_at} />
      </span>
      {openUrl && (
        <Dialog>
          <DialogTrigger asChild>
            <Button
              size="icon"
              variant="ghost"
              className="size-7 shrink-0"
              title={openLabel}
              aria-label={openLabel}
              data-testid="remote-control-device-open"
            >
              <QrCode className="size-4" aria-hidden />
            </Button>
          </DialogTrigger>
          <DialogContent className="max-w-xs" data-testid="remote-control-open-dialog">
            <DialogHeader>
              <DialogTitle>{openLabel}</DialogTitle>
            </DialogHeader>
            <ScanCode url={openUrl} size={208} testId="remote-control-open-code" />
            <DialogDescription className="text-center">
              <Trans>The phone must be signed in to Flowpad</Trans>
            </DialogDescription>
          </DialogContent>
        </Dialog>
      )}
      <Button
        size="icon"
        variant="ghost"
        className="size-7 shrink-0"
        onClick={() => setConfirming(true)}
        disabled={busy}
        title={removeLabel}
        aria-label={removeLabel}
        data-testid="remote-control-device-remove"
      >
        <Trash2 className="size-4" aria-hidden />
      </Button>
    </div>
  );
}

const SECTION_TITLE = 'text-[11px] font-semibold uppercase tracking-wide text-foreground';

/**
 * Remote control of THIS machine, as the panel that drops from the top bar's menu: whether it is
 * on, locked or open, and the devices that may unlock it. Content only — `TopBarMoreMenu` owns the
 * popover and the state (`useRemoteControl`), so its menu row says the same from the same read.
 *
 * The machine is unlocked from an allowed device, never here: this panel adds a device (a code the
 * phone scans, then Approve against the short code both screens show), shows the code that opens this
 * machine on a device, removes one, and locks.
 */
export function RemoteControlPanel({ control, className }: { control: RemoteControl; className?: string }) {
  const { t } = useLingui();
  const { currentUser } = useAuth();
  const { status, failed, refusal, busy, reload, scan, notice } = control;

  useEffect(() => {
    void reload();
  }, [reload]);

  const title = (
    <>
      <Cast className="h-3 w-3 shrink-0 text-foreground" aria-hidden />
      <span className={SECTION_TITLE}>
        <Trans>Remote control</Trans>
      </span>
    </>
  );

  if (!status || !status.available) {
    const unavailable: Record<RemoteControlUnavailableReason, string> = {
      signed_out: t`Sign in to Flowpad to use remote control.`,
      private: t`Remote control is not available in private mode.`,
      identity: t`Remote control is not available on a machine signed in as an agent.`,
    };
    const state = !status ? (failed ? 'error' : 'loading') : 'unavailable';
    return (
      <section className={cn('space-y-2', className)} data-testid="remote-control-section" data-state={state}>
        <div className="flex items-center gap-1.5">{title}</div>
        <p className="text-muted-foreground" data-testid="remote-control-unavailable">
          {!status
            ? failed
              ? t`Could not read remote control on this machine.`
              : t`Loading…`
            : ((status.reason && unavailable[status.reason]) ?? unavailable.signed_out)}
        </p>
      </section>
    );
  }

  const { approved, pending } = devicesOf(status);
  const hasDevice = approved.length > 0;
  const openUrl = hubMachinesUrl(cloudManager.cloudAppUrl, status.node_typeid);
  // On while a device may unlock it; open only between an unlock and its deadline.
  const armed = isArmed(status);
  const view = pending ? 'approve' : scan ? 'scan' : 'devices';
  const state = status.on ? 'on' : pending ? 'approve' : scan ? 'scan' : hasDevice ? 'locked' : 'no-device';

  const error = (refusal || failed) && (
    <p className="px-1 text-destructive" role="alert" data-testid="remote-control-error">
      {refusal ?? <Trans>That did not work. Try again.</Trans>}
    </p>
  );

  return (
    <section className={cn('space-y-2', className)} data-testid="remote-control-section" data-state={state}>
      <div className="flex items-center gap-1.5">
        {title}
        <span className="text-[11px] text-muted-foreground" data-testid="remote-control-state">
          {status.on ? t`on` : armed ? t`on · locked` : t`off`}
        </span>
        <Switch
          id="remote-control-switch"
          className="ms-auto"
          checked={armed}
          // It is on while a device may unlock it; there is nothing to switch without one.
          disabled={busy || !armed}
          // Turning it down locks at once. It stays on, locked, until its devices are removed.
          onCheckedChange={() => void control.lock()}
          aria-label={t`Remote control`}
          data-testid="remote-control-switch"
        />
      </div>

      {view === 'devices' && notice?.kind === 'denied' && (
        <p className="text-foreground" data-testid="remote-control-notice" data-kind="denied">
          <Trans>The phone was not added.</Trans>
        </p>
      )}
      {view === 'devices' && notice?.kind === 'removed' && (
        <p className="text-foreground" data-testid="remote-control-notice" data-kind="removed">
          <Trans>{notice.label} was removed. It can no longer control this machine.</Trans>
        </p>
      )}
      {view === 'devices' && !hasDevice && notice?.kind !== 'removed' && (
        <p className="text-muted-foreground" data-testid="remote-control-hint">
          <Trans>Add a device to turn this on.</Trans>
        </p>
      )}
      {view === 'devices' && hasDevice && !status.on && (
        <p className="flex items-center gap-1.5 text-muted-foreground" data-testid="remote-control-locked">
          <Lock className="size-3.5 shrink-0" aria-hidden />
          <Trans>Locked. Unlock it from an allowed device.</Trans>
        </p>
      )}
      {status.on && (
        <div
          className="flex items-center gap-2 rounded-md border border-amber-500/40 bg-amber-500/5 py-1 pe-1 ps-2"
          data-testid="remote-control-open-row"
        >
          <span className="min-w-0 truncate font-medium text-amber-600 dark:text-amber-400">
            {currentUser?.email ?? ''}
          </span>
          <span className="min-w-0 flex-1 text-muted-foreground">
            {status.open_until && <RemoteControlTimeLeft until={status.open_until} />}
          </span>
          <Button
            size="sm"
            variant="outline"
            className={ROW_BUTTON}
            onClick={() => void control.lock()}
            disabled={busy}
            data-testid="remote-control-lock"
          >
            <Trans>Lock now</Trans>
          </Button>
        </div>
      )}

      {view === 'scan' && scan && (
        <div className="space-y-2 border-t border-border pt-2" data-testid="remote-control-scan">
          <div className="flex items-center gap-1.5">
            <Smartphone className="size-3.5 shrink-0 text-foreground" aria-hidden />
            <span className={SECTION_TITLE}>
              <Trans>Add a device</Trans>
            </span>
          </div>
          <ScanCode url={scan.url} size={144} testId="remote-control-scan-code" />
          <p className="text-center text-muted-foreground">
            <Trans>The phone must be signed in to Flowpad</Trans>
          </p>
          {error}
          <div className="flex justify-end px-1 py-1">
            <Button
              size="sm"
              variant="outline"
              className={ROW_BUTTON}
              onClick={control.cancelAdd}
              data-testid="remote-control-scan-cancel"
            >
              <Trans>Cancel</Trans>
            </Button>
          </div>
        </div>
      )}

      {view === 'approve' && pending && (
        <div className="space-y-2 border-t border-border pt-2" data-testid="remote-control-approve">
          <div className="flex items-center gap-1.5">
            <Smartphone className="size-3.5 shrink-0 text-foreground" aria-hidden />
            <span className={SECTION_TITLE}>
              <Trans>Approve this phone?</Trans>
            </span>
          </div>
          <div className="flex items-center gap-2 px-1 text-sm text-foreground">
            <Smartphone className="size-4 shrink-0 text-muted-foreground" aria-hidden />
            <span className="min-w-0 truncate" data-testid="remote-control-approve-label">
              {pending.label}
            </span>
          </div>
          <DeviceCode code={pending.code} dashed />
          <p className="px-1 text-muted-foreground">
            <Trans>The phone shows the same code.</Trans>
          </p>
          {error}
          <div className="flex justify-end gap-2 px-1 py-1">
            <Button
              size="sm"
              variant="outline"
              onClick={() => void control.deny(pending)}
              disabled={busy}
              data-testid="remote-control-deny"
            >
              <Trans>Deny</Trans>
            </Button>
            <Button
              size="sm"
              onClick={() => void control.approve(pending)}
              disabled={busy}
              data-testid="remote-control-approve-button"
            >
              <Trans>Approve</Trans>
            </Button>
          </div>
        </div>
      )}

      {view === 'devices' && (
        <div className="space-y-1 border-t border-border pt-2">
          <div className="flex items-center gap-1.5">
            <KeyRound className="h-3 w-3 shrink-0 text-foreground" aria-hidden />
            <span className={SECTION_TITLE}>
              <Trans>Devices</Trans>
            </span>
            <span className="text-[11px] text-muted-foreground" data-testid="remote-control-device-count">
              {approved.length}
            </span>
          </div>
          {approved.map((device) => (
            <DeviceRow
              key={device.device_id}
              device={device}
              openUrl={openUrl}
              busy={busy}
              onRemove={() => void control.removeDevice(device)}
            />
          ))}
          <div className="flex items-center gap-2 px-1 py-1">
            <span className="min-w-0 flex-1 text-muted-foreground" data-testid="remote-control-no-devices">
              {!hasDevice && <Trans>No devices</Trans>}
            </span>
            <Button
              size="sm"
              variant={hasDevice ? 'outline' : 'default'}
              className={hasDevice ? ROW_BUTTON : 'shrink-0'}
              onClick={() => void control.addDevice()}
              disabled={busy}
              data-testid="remote-control-add-device"
            >
              <Trans>Add a device</Trans>
            </Button>
          </div>
          {error}
        </div>
      )}
    </section>
  );
}
