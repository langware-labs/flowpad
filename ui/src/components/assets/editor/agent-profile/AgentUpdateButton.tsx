import type { Deployment } from '@sdk';
import { Trans } from '@lingui/react/macro';
import { ArrowUp, Loader2 } from 'lucide-react';

import {
  UpdateState,
  useCommitsNotice,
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
  const { state, press } = useUpdateInOnePress(deployment);
  const notice = useCommitsNotice(deployment);
  if (state === UpdateState.Current) return null;
  const running = state === UpdateState.Running;
  return (
    <Button size="sm" disabled={running} onClick={() => void press()} title={notice} data-testid="agent-update">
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
