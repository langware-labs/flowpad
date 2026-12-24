import { useLingui } from '@lingui/react/macro';

import { ConnectButton } from '@src/components/oauth/ConnectButton';
import { errorMessage } from '@src/lib/error-message';
import { notify } from '@src/notifications';
import { humanizeType } from '@src/utils/humanize';

/** The connection an item or a row is about: its provider and scope group. */
interface Connection {
  connection: string;
  group: string;
  scopes: string[];
}

/** A connection by the name a person knows it: `slack` → "Slack", `google` + `calendar` → "Google Calendar". */
export const connectionName = ({ connection, group }: Pick<Connection, 'connection' | 'group'>) =>
  humanizeType(`${connection} ${group}`);

/** Connect, on the screens that publish an agent: the one Connect button, sized for a row, saying why it failed. */
export function ConnectHere({
  to,
  disabled,
  variant,
  testId,
  onGranted,
}: {
  to: Connection;
  disabled: boolean;
  variant?: 'default' | 'outline';
  testId: string;
  onGranted: () => void;
}) {
  const { t } = useLingui();
  const name = connectionName(to);
  return (
    <ConnectButton
      provider={to.connection}
      group={to.group || undefined}
      scopes={to.scopes}
      size="sm"
      variant={variant}
      className="h-6 px-2 text-xs"
      disabled={disabled}
      testId={testId}
      onGranted={onGranted}
      onError={(e) =>
        notify.error({
          title: t`Could not connect ${name}`,
          message: errorMessage(e, t`It failed.`),
          forceToast: true,
        })
      }
    />
  );
}
