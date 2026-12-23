import { useEffect, useState } from 'react';
import { Laptop, Loader2 } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import { deviceKey, deviceLabel, remoteAccess, remoteAccessReason, type DeviceKey } from '@sdk';
import { DeviceCode } from '@src/components/remote-control/RemoteControlPanel';
import { Button } from '@src/components/ui/button';
import { Input } from '@src/components/ui/input';
import { Label } from '@src/components/ui/label';
import { AddAccessKeyDialog } from './AddAccessKeyDialog';
import { displayMachineName } from './hand-off-to-app';

type Failure = 'no_key' | 'disconnected' | 'expired' | 'unknown';

export interface DeviceSetupPageProps {
  /** `DockPointer.deviceRequest`: the request the scanned code carries, and the machine that shows it. */
  request: { id: string; node: string };
  machineName: string | null | undefined;
  /** Where the passkey's emailed code goes: the signed-in person's own address. */
  email: string;
  /** The signed-in person's first name: the phone starts as "<name>'s phone". */
  ownerName?: string | null;
  /** The account has no passkey yet. */
  firstKey: boolean;
  /** Cancel, or the offer was sent: back to the machines. `offered` says which. */
  onDone: (offered: boolean) => void;
  /** For tests: this browser's key, in place of the one in IndexedDB. */
  device?: DeviceKey;
}

/**
 * "Add this phone to <machine>" — the page a scanned code opens. It names the phone (the machine
 * lists it under that name), shows this browser's short code (the machine will show the same one),
 * and Continue makes a passkey on this phone, then offers the phone to the machine. Nothing is
 * allowed yet: the person approves it there.
 *
 * The passkey step is the account's own Add access key (an emailed code, then the browser's
 * prompt), tied to the same request, so the machine accepts that key when it approves the phone.
 */
export function DeviceSetupPage({
  request,
  machineName,
  email,
  ownerName,
  firstKey,
  onDone,
  device: given,
}: DeviceSetupPageProps) {
  const { t } = useLingui();
  const [device, setDevice] = useState<DeviceKey | null>(given ?? null);
  const [failure, setFailure] = useState<Failure | null>(null);
  const [passkeyOpen, setPasskeyOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const machine = displayMachineName(machineName) || t`your machine`;
  const label = deviceLabel();
  const [name, setName] = useState(() => (ownerName ? t`${ownerName}'s phone` : t`My phone`));

  useEffect(() => {
    if (given) return;
    let alive = true;
    deviceKey().then(
      (key) => alive && setDevice(key),
      (error) => {
        console.error('[DeviceSetupPage] no device key', error);
        if (alive) setFailure('no_key');
      },
    );
    return () => {
      alive = false;
    };
  }, [given]);

  const offer = async () => {
    if (!device) return;
    setBusy(true);
    setFailure(null);
    try {
      await remoteAccess.offerThisDevice(request.node, request.id, device, name);
      onDone(true);
    } catch (error) {
      console.error('[DeviceSetupPage] offer failed', error);
      const reason = remoteAccessReason(error);
      setFailure(reason === 'disconnected' ? 'disconnected' : reason ? 'expired' : 'unknown');
    } finally {
      setBusy(false);
    }
  };

  const failureText: Record<Failure, string> = {
    no_key: t`This browser cannot keep a device key. Open the link in Safari or Chrome.`,
    disconnected: t`The machine is off, or Flowpad is closed on it.`,
    expired: t`The code is no longer valid. Press Add a device at the machine and scan again.`,
    unknown: t`That did not work. Try again.`,
  };

  return (
    <div
      className="mx-auto flex w-full max-w-sm flex-col items-center gap-4 px-6 py-10 text-center"
      data-testid="device-setup-page"
    >
      <Laptop className="size-12 text-muted-foreground" aria-hidden />
      <h2 className="text-lg font-semibold text-foreground">
        <Trans>Add this phone to {machine}</Trans>
      </h2>
      <div className="flex w-full flex-col gap-1.5 text-start">
        <Label htmlFor="device-setup-name">
          <Trans>Name</Trans>
        </Label>
        <Input
          id="device-setup-name"
          value={name}
          onChange={(e) => setName(e.target.value)}
          maxLength={80}
          disabled={busy}
          data-testid="device-setup-name"
        />
        <span className="text-xs text-muted-foreground" data-testid="device-setup-label">
          {label}
        </span>
      </div>
      <div className="w-full">
        {device ? <DeviceCode code={device.code} /> : <div className="h-11 rounded-md border border-border" />}
      </div>
      <p className="text-xs text-muted-foreground">
        <Trans>{machine} shows this code.</Trans>
      </p>
      {failure && (
        <p className="text-xs text-destructive" role="alert" data-testid="device-setup-error" data-reason={failure}>
          {failureText[failure]}
        </p>
      )}
      <div className="flex w-full flex-col gap-2">
        <Button
          type="button"
          className="h-11 w-full text-sm"
          onClick={() => setPasskeyOpen(true)}
          disabled={!device || busy}
          data-testid="device-setup-continue"
        >
          {busy && <Loader2 className="me-1.5 h-3.5 w-3.5 animate-spin" />}
          <Trans>Continue</Trans>
        </Button>
        <Button
          type="button"
          variant="outline"
          className="h-11 w-full text-sm"
          onClick={() => onDone(false)}
          disabled={busy}
          data-testid="device-setup-cancel"
        >
          <Trans>Cancel</Trans>
        </Button>
      </div>
      <AddAccessKeyDialog
        open={passkeyOpen}
        onOpenChange={setPasskeyOpen}
        email={email}
        firstKey={firstKey}
        request={request}
        onAdded={() => void offer()}
        // This phone already holds one of the account's passkeys: nothing to create, offer the phone.
        onDuplicate={() => void offer()}
      />
    </div>
  );
}
