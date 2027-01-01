import type { Agent, Deployment } from '@sdk';
import { Trans } from '@lingui/react/macro';
import { useEffect, useState } from 'react';

import { useAgentSecrets } from './use-agent-secrets';

/** The keys on the machine people enter, their own or the shared one: whoever is let in can read them there. */
export function KeysTheyCanRead({ agent, deployment }: { agent: Agent; deployment?: Deployment }) {
  const { given, unread } = useAgentSecrets(agent);
  // The deployment's own values, over the project's; null when they could not be read.
  const [own, setOwn] = useState<string[] | null>([]);
  useEffect(() => {
    if (!deployment) return;
    let alive = true;
    void deployment
      .secretsInventory()
      .then(({ secrets }) => alive && setOwn(secrets.map((s) => s.name)))
      .catch(() => alive && setOwn(null));
    return () => {
      alive = false;
    };
  }, [deployment]);
  const keys = [...new Set([...given, ...(own ?? [])])];
  const partial = unread || own === null;
  if (keys.length === 0 && !partial) return null;
  return (
    <p className="text-xs text-amber-500" data-testid="share-keys-notice">
      {partial ? (
        <Trans>Everyone you let in can read this agent&apos;s keys. The list of keys could not be read.</Trans>
      ) : (
        <Trans>
          Everyone you let in can read these keys: <span className="font-mono">{keys.join(', ')}</span>
        </Trans>
      )}
    </p>
  );
}
