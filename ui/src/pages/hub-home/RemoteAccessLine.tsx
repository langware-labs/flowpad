import { useState } from 'react';
import { Lock } from 'lucide-react';
import { Trans } from '@lingui/react/macro';
import { remoteAccess } from '@sdk';
import { RemoteControlTimeLeft } from '@src/components/remote-control/RemoteControlPanel';
import { ROW_BUTTON, UnlockFailureText } from '@src/components/remote-control/UnlockFailureText';
import { UnlockRemoteControlSheet } from '@src/components/remote-control/UnlockRemoteControlSheet';
import { useRemoteAccess, type RemoteAccess } from '@src/components/remote-control/useRemoteAccess';
import { rememberRemoteControlMachine } from '@src/components/remote-control/machine-of-conversation';
import { Button } from '@src/components/ui/button';
import { DockPointer, NODE_PARAM } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { displayMachineName } from './hand-off-to-app';

const LINE = 'flex min-w-0 items-center gap-1.5 text-xs text-muted-foreground';

/** Open the machine's Remote control conversation in the product's own conversation view. */
export function useOpenRemoteControlConversation(): (nodeTypeId: string) => Promise<void> {
  const { navigation } = useDockNavigation();
  return async (nodeTypeId) => {
    const { conversation_id } = await remoteAccess.conversation(nodeTypeId);
    rememberRemoteControlMachine(conversation_id, nodeTypeId);
    // The node rides along: the conversation's banner asks that machine whether it is open.
    navigation.openDockOnThisPage(DockPointer.forConversation(conversation_id).withOption(NODE_PARAM, nodeTypeId));
  };
}

/** Unlock the machine for `hours`, then open its conversation. */
export function useUnlockAndOpen(
  nodeTypeId: string | null,
  access: RemoteAccess | null,
): (hours: number) => Promise<void> {
  const openConversation = useOpenRemoteControlConversation();
  return async (hours) => {
    if (!nodeTypeId || !access) return;
    // Made before the machine opens: what the assistant says on opening is written into it.
    await remoteAccess.conversation(nodeTypeId).catch((e) => console.error(e));
    if (await access.unlock(hours)) await openConversation(nodeTypeId).catch((e) => console.error(e));
  };
}

export interface RemoteAccessLineProps {
  /** The machine: a compute_node typeid. */
  nodeTypeId: string;
  machineName: string | null | undefined;
  /** What to show for a machine no device was ever added to (the page's older access-key line). */
  whenOff?: React.ReactNode;
  /** For tests: the state to show, in place of asking the machine. */
  access?: RemoteAccess;
}

/**
 * A machine card's remote-control line, on the hub page: what the MACHINE says about itself and
 * about this device. Locked with Unlock (hours, then the fingerprint, then its conversation
 * opens), open with the time left, disconnected, or "this phone is not approved".
 */
export function RemoteAccessLine({ nodeTypeId, machineName, whenOff = null, access: given }: RemoteAccessLineProps) {
  const own = useRemoteAccess(given ? null : nodeTypeId);
  const access = given ?? own;
  const openConversation = useOpenRemoteControlConversation();
  const [sheetOpen, setSheetOpen] = useState(false);
  const { view, failure, busy } = access;
  const machine = displayMachineName(machineName);

  const unlock = useUnlockAndOpen(nodeTypeId, access);

  if (view.state === 'loading') return null;
  if (view.state === 'off') return <>{whenOff}</>;

  const line = (text: React.ReactNode, action?: React.ReactNode) => (
    <span className={LINE} data-testid="remote-access-line" data-state={view.state}>
      <Lock className="size-3.5 shrink-0" aria-hidden />
      <span className="min-w-0 flex-1 truncate">{text}</span>
      {action}
    </span>
  );
  const note = (text: React.ReactNode) => (
    <p className="text-xs text-foreground" data-testid="remote-access-note">
      {text}
    </p>
  );

  if (view.state === 'disconnected') {
    return (
      <>
        {line(
          <Trans>Remote control · Disconnected</Trans>,
          <Button
            size="sm"
            variant="outline"
            className={ROW_BUTTON}
            onClick={() => void access.refresh()}
            data-testid="remote-access-refresh"
          >
            <Trans>Refresh</Trans>
          </Button>,
        )}
        <p className="text-xs text-muted-foreground" data-testid="remote-access-note">
          <Trans>The machine is off, or Flowpad is closed on it.</Trans>
        </p>
      </>
    );
  }

  if (view.state === 'open') {
    return line(
      <>
        <Trans>Remote control · Open</Trans>
        {view.until && (
          <>
            {' · '}
            <RemoteControlTimeLeft until={view.until} />
          </>
        )}
      </>,
      <Button
        size="sm"
        className={ROW_BUTTON}
        onClick={() => void openConversation(nodeTypeId).catch((e) => console.error(e))}
        data-testid="remote-access-open"
      >
        <Trans>Open</Trans>
      </Button>,
    );
  }

  if (view.state === 'not_approved') {
    return (
      <>
        {line(<Trans>Remote control · Locked</Trans>)}
        {note(<Trans>This phone is not approved. Add it at the machine.</Trans>)}
        <div>
          <Button
            size="sm"
            variant="outline"
            className={ROW_BUTTON}
            onClick={() => void access.refresh()}
            data-testid="remote-access-machines"
          >
            <Trans>Machines</Trans>
          </Button>
        </div>
      </>
    );
  }

  if (view.state === 'pending') {
    return (
      <>
        {line(<Trans>Remote control · Locked</Trans>)}
        {note(
          access.code ? (
            <Trans>Approve this phone at the machine. Code {access.code}.</Trans>
          ) : (
            <Trans>Approve this phone at the machine.</Trans>
          ),
        )}
      </>
    );
  }

  return (
    <>
      {line(
        <Trans>Remote control · Locked</Trans>,
        <Button
          size="sm"
          className={ROW_BUTTON}
          onClick={() => setSheetOpen(true)}
          disabled={busy}
          data-testid="remote-access-unlock"
        >
          <Trans>Unlock</Trans>
        </Button>,
      )}
      {failure && (
        <>
          {note(<UnlockFailureText failure={failure} />)}
          <div>
            <Button
              size="sm"
              variant="outline"
              className={ROW_BUTTON}
              onClick={() => setSheetOpen(true)}
              disabled={busy}
              data-testid="remote-access-try-again"
            >
              <Trans>Try again</Trans>
            </Button>
          </div>
        </>
      )}
      <UnlockRemoteControlSheet
        open={sheetOpen}
        onOpenChange={setSheetOpen}
        machine={machine}
        hoursOptions={access.hoursOptions}
        onUnlock={(hours) => void unlock(hours)}
      />
    </>
  );
}
