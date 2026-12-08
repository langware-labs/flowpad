import { Trans } from '@lingui/react/macro';
import type { UnlockFailure } from '@sdk';

/** The small button of a Remote control row, wherever one is drawn. */
export const ROW_BUTTON = 'h-7 shrink-0 px-2.5 text-xs';

/** Why the machine is still locked after an unlock that did not open it. */
export function UnlockFailureText({ failure }: { failure: UnlockFailure }) {
  switch (failure) {
    case 'cancelled':
      return <Trans>Still locked. The fingerprint was cancelled.</Trans>;
    case 'unsupported':
      return <Trans>Still locked. A passkey cannot be used on this page.</Trans>;
    case 'not_approved':
      return <Trans>This phone is not approved. Add it at the machine.</Trans>;
    case 'disconnected':
      return <Trans>The machine is off, or Flowpad is closed on it.</Trans>;
    default:
      return <Trans>Still locked. The machine did not accept it.</Trans>;
  }
}
