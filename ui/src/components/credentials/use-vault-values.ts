import { useState } from 'react';
import { plural } from '@lingui/core/macro';
import { useLingui } from '@lingui/react/macro';
import { credentialsService } from '@sdk';
import { describeApiError } from '@src/lib/error-message';

/** What refuses a fetch and the vault's row already says: locked, not installed, no access. */
const SAID_BY_THE_ROW = ['denied', 'sealed', 'needs_connection', 'manager_missing'];

/** A credential's values fetched from a vault into this computer, or published into it: `busy` while it runs, and
 *  `note`, what did not work, for the vault's row. `after`: what the screen reads again, however it ended. */
export function useVaultValues(name: string, projectId: string, after: () => Promise<unknown> | void) {
  const { t } = useLingui();
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');

  const run = async <T>(work: () => Promise<T>, otherwise: string, said: string[] = []): Promise<T | null> => {
    setBusy(true);
    setNote('');
    try {
      return await work();
    } catch (error) {
      const { code, message } = describeApiError(error, otherwise);
      if (!said.includes(code ?? '')) setNote(message);
      return null;
    } finally {
      await after();
      setBusy(false);
    }
  };
  const fetch = async (otherwise: string, conversationId?: string) => {
    const work = () => credentialsService.fetch(name, projectId, conversationId);
    const res = await run(work, otherwise, SAID_BY_THE_ROW);
    if (res?.missing.length && !res.denied.length)
      setNote(t`The vault holds no value for it yet. Ask its owner to publish it.`);
    return res;
  };
  const publish = (vault: string) =>
    run(() => credentialsService.publish(name, projectId, vault), t`It was not written.`);
  /** What the row says while `count` values wait for the vault to be opened. */
  const need = (count: number) => ({
    word: plural(count, { one: '# value waits', other: '# values wait' }),
    label: t`Unlock and fetch`,
  });
  return { busy, note, fetch, publish, need };
}
