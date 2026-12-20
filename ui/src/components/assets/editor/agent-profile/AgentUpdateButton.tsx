import type { Deployment } from '@sdk';
import { Trans, useLingui } from '@lingui/react/macro';
import { ArrowUp, Loader2 } from 'lucide-react';

import {
  UpdateState,
  useLocalVersion,
  useUpdateInOnePress,
} from '@src/components/project-deployments/use-deployment-update';
import { Button } from '@src/components/ui/button';

const UpdateLabel = () => (
  <>
    <ArrowUp className="h-3.5 w-3.5" />
    <Trans>Update</Trans>
  </>
);

/** The agent page's Update, for an agent on one cloud machine: one press, the same machine and settings. */
export function AgentUpdateButton({ deployment }: { deployment: Deployment }) {
  const { t } = useLingui();
  const { state, press } = useUpdateInOnePress(deployment);
  const local = useLocalVersion(deployment);
  const changes = (local?.uncommitted ?? 0) + (local?.unpushed ?? 0);
  if (state === UpdateState.Current) return null;
  const running = state === UpdateState.Running;
  return (
    <Button
      size="sm"
      disabled={running}
      onClick={() => void press()}
      title={local?.commit && changes > 0 ? t`Also commits and pushes your changes` : undefined}
      data-testid="agent-update"
    >
      {running ? (
        <>
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
          <Trans>Updating…</Trans>
        </>
      ) : (
        <UpdateLabel />
      )}
    </Button>
  );
}

/** On several cloud machines: Update opens their list, where the person picks which one. */
export function AgentUpdatePicker({ onOpen }: { onOpen: () => void }) {
  return (
    <Button size="sm" onClick={onOpen} data-testid="agent-update">
      <UpdateLabel />
    </Button>
  );
}
