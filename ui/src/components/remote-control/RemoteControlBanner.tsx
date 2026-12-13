import { useState } from 'react';
import { Lock } from 'lucide-react';
import { Trans } from '@lingui/react/macro';
import { Button } from '@src/components/ui/button';
import { RemoteControlTimeLeft } from './RemoteControlPanel';
import { ROW_BUTTON, UnlockFailureText } from './UnlockFailureText';
import { UnlockRemoteControlSheet } from './UnlockRemoteControlSheet';
import type { RemoteAccess } from './useRemoteAccess';

/**
 * The strip over a machine's Remote control conversation, on the device that drives it: open with
 * the time left and Lock, or locked — and why — with Unlock (hours, then the fingerprint).
 *
 * The assistant on the machine runs apart from this connection: when the time ends while it works,
 * the strip says it is still working, and the conversation shows its answer once unlocked again.
 */
export function RemoteControlBanner({ access, machine }: { access: RemoteAccess; machine: string }) {
  const [sheetOpen, setSheetOpen] = useState(false);
  const { view, failure, busy } = access;
  if (view.state === 'loading') return null;

  const unlock = (
    <span className="ms-auto">
      <Button
        size="sm"
        className={ROW_BUTTON}
        onClick={() => setSheetOpen(true)}
        disabled={busy}
        data-testid="remote-control-banner-unlock"
      >
        <Trans>Unlock</Trans>
      </Button>
    </span>
  );

  let text: React.ReactNode;
  let action: React.ReactNode = null;
  let open = false;
  switch (view.state) {
    case 'open':
      open = true;
      text = (
        <>
          <Trans>Open</Trans>
          {view.until && (
            <>
              {' · '}
              <RemoteControlTimeLeft until={view.until} />
            </>
          )}
        </>
      );
      action = (
        <span className="ms-auto">
          <Button
            size="sm"
            variant="outline"
            className={ROW_BUTTON}
            onClick={() => void access.lock()}
            disabled={busy}
            data-testid="remote-control-banner-lock"
          >
            <Trans>Lock</Trans>
          </Button>
        </span>
      );
      break;
    case 'disconnected':
      text = <Trans>Disconnected · the machine is off, or Flowpad is closed on it.</Trans>;
      action = (
        <span className="ms-auto">
          <Button
            size="sm"
            variant="outline"
            className={ROW_BUTTON}
            onClick={() => void access.refresh()}
            data-testid="remote-control-banner-refresh"
          >
            <Trans>Refresh</Trans>
          </Button>
        </span>
      );
      break;
    case 'not_approved':
    case 'pending':
    case 'off':
      text = <Trans>This phone is not approved. Add it at the machine.</Trans>;
      break;
    default:
      text = failure ? (
        <UnlockFailureText failure={failure} />
      ) : view.why === 'you' ? (
        <Trans>Locked · you locked it</Trans>
      ) : view.why === 'machine' ? (
        <Trans>Locked at the machine</Trans>
      ) : view.why === 'expired' ? (
        view.running ? (
          <Trans>Locked · the time ended. The assistant is still working on your machine.</Trans>
        ) : (
          <Trans>Locked · the time ended.</Trans>
        )
      ) : (
        <Trans>Locked</Trans>
      );
      action = unlock;
  }

  return (
    <div
      // Stays under the header while the messages scroll: it says whether what is typed below will be taken.
      // The negative offsets undo the feed's own padding (`px-4 pt-3`), so the strip spans the width and sits flush.
      className="sticky -top-3 z-10 -mx-4 flex items-center gap-2 border-b border-border bg-background px-4 py-2 text-xs text-foreground"
      data-testid="remote-control-banner"
      data-state={view.state}
      data-why={view.state === 'locked' ? (view.why ?? '') : undefined}
    >
      {open ? (
        <span className="h-2 w-2 shrink-0 rounded-full bg-green-500" aria-hidden />
      ) : (
        <Lock className="size-3.5 shrink-0" aria-hidden />
      )}
      <span className="min-w-0">{text}</span>
      {action}
      <UnlockRemoteControlSheet
        open={sheetOpen}
        onOpenChange={setSheetOpen}
        machine={machine}
        hoursOptions={access.hoursOptions}
        onUnlock={(hours) => void access.unlock(hours)}
      />
    </div>
  );
}
