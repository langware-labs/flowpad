import type { Agent } from '@sdk';
import { useLingui } from '@lingui/react/macro';
import { Loader2 } from 'lucide-react';
import { useState } from 'react';

import { Button } from '@src/components/ui/button';
import { errorMessage } from '@src/lib/error-message';
import { notify } from '@src/notifications';

/**
 * Save this computer's edits of `agent` to its project's hub repo (`agent.publish({force: true})`), then
 * `onPublished` — called after a refusal too, so the caller re-reads the version either way. "Publish" is the word
 * for putting an agent on a machine, so this one says what it does.
 */
export function AgentPublishButton({
  agent,
  onPublished,
  className,
  testId,
}: {
  agent: Agent;
  onPublished?: () => void | Promise<void>;
  className?: string;
  testId: string;
}) {
  const { t } = useLingui();
  const [busy, setBusy] = useState(false);

  const publish = async () => {
    if (busy) return;
    setBusy(true);
    try {
      await agent.publish({ force: true });
      notify.success({ title: t`Saved to the hub` });
    } catch (error) {
      notify.error({
        title: t`Could not save to the hub`,
        message: errorMessage(error, t`Saving to the hub failed.`),
        forceToast: true,
      });
    } finally {
      setBusy(false);
      await onPublished?.();
    }
  };

  return (
    <Button size="sm" className={className} disabled={busy} onClick={() => void publish()} data-testid={testId}>
      {busy && <Loader2 className="me-1 h-3 w-3 animate-spin" />}
      {t`Save to hub`}
    </Button>
  );
}
