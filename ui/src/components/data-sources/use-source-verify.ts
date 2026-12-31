/**
 * Re-run ONE source's setup check — the "verify" verb of a channel's row, whose
 * result is a toast. An error's card has its own (`errors/ErrorsProvider.tsx`).
 *
 * Idempotent, so it is safe to press after every attempt: pair the phone,
 * invite the bot, press, repeat for whatever is still listed.
 *
 * `verify` never throws: a failed call is an outcome too, and says so.
 */
import { useCallback, useState } from 'react';
import type { DataSource } from '@sdk';
import { useLingui } from '@lingui/react/macro';
import { notify } from '@src/notifications';
import { errorMessage } from '@src/lib/error-message';

export function useSourceVerify(source: DataSource) {
  const { t } = useLingui();
  const [busy, setBusy] = useState(false);

  const verify = useCallback(async () => {
    setBusy(true);
    try {
      const result = await source.verify();
      // Not ready is not an error — nothing failed, the user simply has one more
      // step. A red toast would send them looking for a broken thing.
      if (result.ready) notify.success({ title: source.name || source.provider, message: result.detail });
      else notify.info({ title: t`Not ready yet`, message: result.detail });
    } catch (error) {
      const message = errorMessage(error, t`The check did not run.`);
      notify.error({ title: t`Could not verify ${source.name || source.provider}`, message });
    } finally {
      setBusy(false);
    }
  }, [source, t]);

  return { verify, busy };
}
