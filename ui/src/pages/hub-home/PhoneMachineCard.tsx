import { useEffect, useState } from 'react';
import { ArrowUpCircle, KeyRound, Loader2, Lock, MoreVertical, Trash2, UserPlus, type LucideIcon } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import { formatClock } from '@src/components/lens-viewer/shared/format-utils';
import { DeviceCode, RemoteControlTimeLeft } from '@src/components/remote-control/RemoteControlPanel';
import { UnlockFailureText } from '@src/components/remote-control/UnlockFailureText';
import { PHONE_SHEET, UnlockRemoteControlSheet } from '@src/components/remote-control/UnlockRemoteControlSheet';
import { useRemoteAccess, type RemoteAccess } from '@src/components/remote-control/useRemoteAccess';
import { Button } from '@src/components/ui/button';
import { Sheet, SheetContent, SheetDescription, SheetTitle } from '@src/components/ui/sheet';
import { useOpenRemoteControlConversation, useUnlockAndOpen } from './RemoteAccessLine';

const WIDE = 'h-11 w-full text-sm';

/** "Starting · 0:08", counting from `since` (epoch ms). */
export function StartingFor({ since }: { since: number }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = window.setInterval(() => setNow(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, []);
  return (
    <>
      <Trans>Starting</Trans>
      {' · '}
      <span className="tabular-nums">{formatClock(now - since)}</span>
    </>
  );
}

/**
 * The one button of a cloud machine: Open; once pressed it waits for the machine and opens by itself; and
 * Try again after a start that failed.
 */
export function OpenMachineButton({
  opening,
  failed,
  disabled,
  onOpen,
}: {
  opening: boolean;
  failed: boolean;
  disabled?: boolean;
  onOpen: () => void;
}) {
  return (
    <Button
      className={opening ? `${WIDE} text-[var(--mobile-quiet)] disabled:opacity-100` : WIDE}
      variant={opening ? 'outline' : 'default'}
      onClick={onOpen}
      disabled={disabled || opening}
      data-testid="sandbox-open"
      data-state={opening ? 'opening' : failed ? 'failed' : 'ready'}
    >
      {opening ? (
        <>
          <Loader2 className="animate-spin" aria-hidden />
          <Trans>Opens when ready</Trans>
        </>
      ) : failed ? (
        <Trans>Try again</Trans>
      ) : (
        <Trans>Open</Trans>
      )}
    </Button>
  );
}

export interface PhoneMachineCardProps {
  /** The machine's name, as a sentence says it (no "@"). */
  name: string;
  Icon: LucideIcon;
  /** "Running", and the dot's colour class. */
  status: React.ReactNode;
  dot: string;
  /** A person's own machine seen from another device: its compute_node typeid. Null for any other machine. */
  nodeTypeId: string | null;
  /** The one button of a machine remote control says nothing about: Open, Launch. */
  action?: React.ReactNode;
  onMore: () => void;
  /** For tests: the state to show, in place of asking the machine. */
  access?: RemoteAccess;
}

/**
 * A machine on the phone's Machines page: its name, its state in one line, and the one thing to do
 * next. For a person's own machine that is what the MACHINE says about this phone — approve it there,
 * Unlock, or Continue while it is open. Everything else about the machine is behind ⋮.
 */
export function PhoneMachineCard({
  name,
  Icon,
  status,
  dot,
  nodeTypeId,
  action,
  onMore,
  access: given,
}: PhoneMachineCardProps) {
  const { t } = useLingui();
  const own = useRemoteAccess(given ? null : nodeTypeId);
  const access = nodeTypeId ? (given ?? own) : null;
  const openConversation = useOpenRemoteControlConversation();
  const [sheetOpen, setSheetOpen] = useState(false);
  const view = access?.view ?? null;

  const unlock = useUnlockAndOpen(nodeTypeId, access);

  const said: React.ReactNode =
    view?.state === 'pending' ? (
      <Trans>Waiting for approval</Trans>
    ) : view?.state === 'locked' || view?.state === 'not_approved' ? (
      <Trans>Locked</Trans>
    ) : view?.state === 'open' ? (
      <>
        <Trans>Open</Trans>
        {view.until && (
          <>
            {' · '}
            <RemoteControlTimeLeft until={view.until} />
          </>
        )}
      </>
    ) : null;
  const note = (text: React.ReactNode) => (
    <p className="text-xs text-muted-foreground" data-testid="remote-access-note">
      {text}
    </p>
  );

  let body: React.ReactNode = null;
  if (!view || view.state === 'off') body = action ?? null;
  else if (view.state === 'pending')
    body = (
      <div className="flex flex-col items-center gap-2 text-center">
        <span className="text-sm font-medium text-foreground">
          <Trans>Approve this phone on {name}</Trans>
        </span>
        {access?.code && (
          <div className="w-full">
            <DeviceCode code={access.code} />
          </div>
        )}
        <span className="text-xs text-muted-foreground">
          <Trans>{name} shows this code.</Trans>
        </span>
      </div>
    );
  else if (view.state === 'locked')
    body = (
      <>
        <Button
          type="button"
          className={WIDE}
          onClick={() => setSheetOpen(true)}
          disabled={access?.busy}
          data-testid="remote-access-unlock"
        >
          <Lock aria-hidden />
          <Trans>Unlock</Trans>
        </Button>
        {access?.failure && note(<UnlockFailureText failure={access.failure} />)}
      </>
    );
  else if (view.state === 'open')
    body = (
      <div className="flex gap-2">
        <Button
          type="button"
          className={WIDE}
          onClick={() => nodeTypeId && void openConversation(nodeTypeId).catch((e) => console.error(e))}
          data-testid="remote-access-open"
        >
          <Trans>Continue</Trans>
        </Button>
        <Button
          type="button"
          variant="outline"
          className="h-11 shrink-0 text-sm"
          onClick={() => void access?.lock()}
          disabled={access?.busy}
          data-testid="remote-access-lock"
        >
          <Trans>Lock</Trans>
        </Button>
      </div>
    );
  else if (view.state === 'not_approved')
    body = note(<Trans>This phone is not approved. Add it at the machine.</Trans>);
  else if (view.state === 'disconnected')
    body = (
      <>
        {note(<Trans>The machine is off, or Flowpad is closed on it.</Trans>)}
        <Button
          type="button"
          variant="outline"
          className={WIDE}
          onClick={() => void access?.refresh()}
          data-testid="remote-access-refresh"
        >
          <Trans>Refresh</Trans>
        </Button>
      </>
    );

  return (
    <div
      className="flex flex-col gap-4 rounded-2xl border border-border bg-[var(--mobile-card)] py-4 pe-3 ps-5"
      data-testid="remote-machine-card"
      data-state={view?.state}
    >
      <div className="flex items-center gap-3">
        <Icon className="size-7 shrink-0 text-muted-foreground" aria-hidden />
        <div className="flex min-w-0 flex-1 flex-col">
          <span className="truncate text-lg font-semibold text-foreground" data-testid="remote-machine-name">
            {name}
          </span>
          <span className="flex items-center gap-1.5 text-xs text-muted-foreground" data-testid="remote-machine-status">
            <span className={`h-2 w-2 shrink-0 rounded-full ${dot}`} />
            <span className="min-w-0 truncate">
              {status}
              {said && <> · {said}</>}
            </span>
          </span>
        </div>
        <button
          type="button"
          aria-label={t`More`}
          onClick={onMore}
          className="flex h-11 w-11 shrink-0 items-center justify-center rounded-md text-muted-foreground active:bg-muted"
          data-testid="remote-machine-more"
        >
          <MoreVertical className="size-5" aria-hidden />
        </button>
      </div>
      {body && <div className="flex flex-col gap-2 pe-2">{body}</div>}
      {view?.state === 'locked' && access && (
        <UnlockRemoteControlSheet
          open={sheetOpen}
          onOpenChange={setSheetOpen}
          machine={name}
          hoursOptions={access.hoursOptions}
          onUnlock={(hours) => void unlock(hours)}
        />
      )}
    </div>
  );
}

export interface PhoneMachineMenuProps {
  /** The machine the menu is about, or null when it is closed. */
  name: string | null;
  onClose: () => void;
  onKeys: () => void;
  onShare: () => void;
  /** Absent for a machine that cannot be upgraded from here. */
  onUpgrade?: () => void;
  onRemove: () => void;
}

/** What is behind a machine card's ⋮ on the phone: the rarer things, one row each. */
export function PhoneMachineMenu({ name, onClose, onKeys, onShare, onUpgrade, onRemove }: PhoneMachineMenuProps) {
  const { t } = useLingui();
  const row = (Icon: LucideIcon, text: string, run: () => void, testid: string, danger = false) => (
    <button
      type="button"
      onClick={() => {
        onClose();
        run();
      }}
      className={`flex h-11 w-full items-center gap-3 rounded-md px-1 text-sm active:bg-muted ${danger ? 'text-destructive' : 'text-foreground'}`}
      data-testid={testid}
    >
      <Icon className={`size-[18px] shrink-0 ${danger ? '' : 'text-muted-foreground'}`} aria-hidden />
      <span className="min-w-0 flex-1 truncate text-start">{text}</span>
    </button>
  );
  return (
    <Sheet open={name !== null} onOpenChange={(open) => !open && onClose()}>
      <SheetContent
        side="bottom"
        className={`${PHONE_SHEET} [&>button.absolute]:hidden`}
        data-testid="remote-machine-menu"
      >
        <SheetTitle className="text-base font-semibold">{name}</SheetTitle>
        <SheetDescription className="sr-only">
          <Trans>More about this machine</Trans>
        </SheetDescription>
        <div className="mt-3 flex flex-col">
          {row(KeyRound, t`Devices and access keys`, onKeys, 'remote-machine-menu-keys')}
          {row(UserPlus, t`Share`, onShare, 'remote-machine-menu-share')}
          {onUpgrade && row(ArrowUpCircle, t`Upgrade Flowpad`, onUpgrade, 'remote-machine-menu-upgrade')}
          {row(Trash2, t`Remove machine`, onRemove, 'remote-machine-menu-remove', true)}
        </div>
        <div className="mt-3">
          <Button
            type="button"
            variant="outline"
            className={WIDE}
            onClick={onClose}
            data-testid="remote-machine-menu-close"
          >
            <Trans>Close</Trans>
          </Button>
        </div>
      </SheetContent>
    </Sheet>
  );
}
