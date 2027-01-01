import { useState } from 'react';
import { CircleAlert, Lock } from 'lucide-react';
import { Trans } from '@lingui/react/macro';
import { Button } from '@src/components/ui/button';
import { useIsMobile } from '@src/hooks/use-mobile';
import { cn } from '@src/lib/utils';
import { RemoteControlTimeLeft } from './RemoteControlPanel';
import { UnlockFailureText } from './UnlockFailureText';
import { UnlockRemoteControlSheet } from './UnlockRemoteControlSheet';
import type { RemoteAccess } from './useRemoteAccess';

/**
 * The strip that says a computer takes what this device writes: green with the time left and Lock while it is open,
 * or locked — and why — with Unlock (hours, then the fingerprint). Under the header of its Remote control
 * conversation, and on top of every other screen while it is open (`OpenComputers`), where its text opens that
 * conversation.
 *
 * The assistant on the machine runs apart from this connection: when the time ends while it works,
 * the strip says it is still working, and the conversation shows its answer once unlocked again.
 */
export function RemoteControlBanner({
  access,
  machine,
  onOpen,
}: {
  access: RemoteAccess;
  machine: string;
  onOpen?: () => void;
}) {
  const [sheetOpen, setSheetOpen] = useState(false);
  const phone = useIsMobile();
  const { view, failure, busy } = access;
  if (view.state === 'loading') return null;

  const unlock = (
    <Button size="sm" onClick={() => setSheetOpen(true)} disabled={busy} data-testid="remote-control-banner-unlock">
      <Trans>Unlock</Trans>
    </Button>
  );
  const locked = (why: React.ReactNode) => (
    <>
      <b>
        <Trans>{machine} is locked</Trans>
      </b>
      {why && <> · {why}</>}
    </>
  );

  let text: React.ReactNode;
  let action: React.ReactNode = null;
  switch (view.state) {
    case 'open':
      text = (
        <>
          <b>
            <Trans>{machine} is open</Trans>
          </b>
          {view.until && (
            <>
              {' · '}
              <RemoteControlTimeLeft until={view.until} />
            </>
          )}
        </>
      );
      action = (
        <Button
          size="sm"
          variant="outline"
          onClick={() => void access.lock()}
          disabled={busy}
          data-testid="remote-control-banner-lock"
        >
          <Trans>Lock</Trans>
        </Button>
      );
      break;
    case 'disconnected':
      text = <Trans>{machine} is off, or Flowpad is closed on it</Trans>;
      action = (
        <Button
          size="sm"
          variant="outline"
          onClick={() => void access.refresh()}
          data-testid="remote-control-banner-refresh"
        >
          <Trans>Refresh</Trans>
        </Button>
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
        locked(<Trans>you locked it</Trans>)
      ) : view.why === 'machine' ? (
        locked(<Trans>at the machine</Trans>)
      ) : view.why === 'expired' ? (
        locked(
          view.running ? (
            <Trans>the time ended. The assistant is still working on your machine.</Trans>
          ) : (
            <Trans>the time ended</Trans>
          ),
        )
      ) : (
        locked(null)
      );
      action = unlock;
  }

  const open = view.state === 'open';
  return (
    <div
      className={cn(
        'flex shrink-0 items-center gap-2.5 border-b py-1.5 pe-3 ps-[18px] text-sm text-foreground',
        open
          ? 'border-green-500/45 bg-green-500/15'
          : phone
            ? 'border-[var(--mobile-line)] bg-[var(--mobile-wash)]'
            : 'border-border bg-muted',
      )}
      data-testid="remote-control-banner"
      data-state={view.state}
      data-why={view.state === 'locked' ? (view.why ?? '') : undefined}
    >
      {open ? (
        <span className="size-2 shrink-0 rounded-full bg-green-500" aria-hidden />
      ) : view.state === 'disconnected' ? (
        <CircleAlert className="size-4 shrink-0" aria-hidden />
      ) : (
        <Lock className="size-4 shrink-0" aria-hidden />
      )}
      {onOpen ? (
        <button type="button" className="min-h-9 min-w-0 flex-1 text-start" onClick={onOpen}>
          {text}
        </button>
      ) : (
        <span className="min-w-0 flex-1">{text}</span>
      )}
      {action && <span className="shrink-0">{action}</span>}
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
