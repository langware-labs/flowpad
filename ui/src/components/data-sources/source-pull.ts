/** Reading a source now, and what the reading answered. */
import { useCallback, useState } from 'react';
import type { DataSource, SyncReport } from '@sdk';
import { i18n } from '@lingui/core';
import { msg } from '@lingui/core/macro';
import { notify } from '@src/notifications';
import { errorMessage } from '@src/lib/error-message';

/** What one Pull answered, in one line — read off the generic report only, so every source family (messages,
 *  files, records) says it the same way: "2 new · 1 updated", "Up to date", or why it did not run. */
export function pullSummary(report: SyncReport): { ok: boolean; text: string } {
  if (report.ran === false) return { ok: false, text: report.detail || i18n._(msg`Not fetched`) };
  if (report.health && report.health !== 'ok') {
    return { ok: false, text: report.error_detail || i18n._(msg`The source did not answer`) };
  }
  const parts = [
    report.created ? i18n._(msg`${report.created} new`) : '',
    report.updated ? i18n._(msg`${report.updated} updated`) : '',
    report.removed ? i18n._(msg`${report.removed} removed`) : '',
  ].filter(Boolean);
  return { ok: true, text: parts.length ? parts.join(' · ') : i18n._(msg`Up to date`) };
}

/** Pull one source NOW (`syncNow`: a cycle runs and is reported), never "queued for the next tick" — the one
 *  person-triggered pull every surface shares. Never throws: a failure is its answer. */
export async function pullNow(source: DataSource): Promise<{ ok: boolean; text: string }> {
  try {
    return pullSummary(await source.syncNow());
  } catch (error) {
    return { ok: false, text: errorMessage(error, i18n._(msg`The source could not be pulled`)) };
  }
}

/**
 * Pull changes now. Reports through `notify`, like every verb on these screens: an inline note would be a second
 * result channel, and which one you got would depend on which action you picked. `pulling` holds for the whole
 * cycle, so the control spins until the source has actually been read.
 */
export function useSourcePull(source: DataSource) {
  const [pulling, setPulling] = useState(false);
  const pull = useCallback(async () => {
    setPulling(true);
    try {
      const { ok, text } = await pullNow(source);
      const title = source.name || source.provider;
      if (ok) notify.success({ title, message: text });
      else notify.error({ title, message: text, typeId: source.typeId.toString() });
    } finally {
      setPulling(false);
    }
  }, [source]);
  return { pull, pulling };
}
