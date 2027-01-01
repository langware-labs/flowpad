/**
 * The whole tree of one long job: every step with its state, counts, counters, the
 * failures with their refs, and what is in hand right now. Opened from the activity pill.
 *
 * Reads the LIVE tree by address, and falls back to the receipt once the root has ended
 * and left the live list — the modal must not go blank at the moment the verdict lands.
 */

import { Dialog, DialogContent, DialogHeader, DialogTitle } from '@src/components/ui/dialog';
import { useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { Activity, isTerminal } from '@sdk/activity';
import { notify } from '@src/notifications';
import { Button } from '@src/components/ui/button';
import {
  dropActivity,
  handleActivitySnapshot,
  useActivityReceipt,
  useActivitySpec,
} from '@src/store/activity-store';
import { useActivityDetailsStore } from '@src/store/use-activity-details-store';
import { useElapsedMs } from '@src/hooks/useActivity';
import { humanizeSeconds } from '@src/utils/duration';
import { TypeId } from '@sdk/models/TypeId';
import { DockPointer } from '@src/navigation/DockPointer';
import { buildDockPointer } from '@src/navigation/entity-pointer';
import { useNavigationActions } from '@src/navigation/useDockNavigation';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { ActivityRow } from './ActivityRow';
import { activityOneLiner } from './activity-one-liner';

/** Where a job's subject opens: the entity itself, and for an automation its runs. Null for a subject with no page. */
function subjectLinks(subject: string): { type: string; open: DockPointer; runs: DockPointer | null } | null {
  let typeId: TypeId;
  try {
    typeId = new TypeId(subject);
  } catch {
    return null;
  }
  const open = buildDockPointer({ type: typeId.type, id: typeId.id }, undefined);
  if (!open) return null;
  const runs = typeId.type === 'trigger' ? DockPointer.forAutomations({ place: 'runs', trigger: typeId.id }) : null;
  return { type: typeId.type, open, runs };
}

/** The links from a job to what it is about. Its own component: only a job with a subject needs the router. */
function ActivitySubjectLinks({ subject, onOpen }: { subject: string; onOpen: () => void }) {
  const navigation = useNavigationActions();
  const { t } = useLingui();
  const links = subjectLinks(subject);
  if (!links) return null;
  const Icon = iconForType(links.type);
  const go = (pointer: DockPointer) => {
    onOpen();
    navigation.openDock(pointer);
  };
  return (
    <div className="flex items-center gap-3 text-xs" data-testid="activity-details-links">
      <button
        type="button"
        className="inline-flex items-center gap-1 text-primary hover:underline"
        data-testid="activity-details-open-subject"
        onClick={() => go(links.open)}
      >
        <Icon className="size-3.5" />
        {links.runs ? t`Open automation` : t`Open`}
      </button>
      {links.runs && (
        <button
          type="button"
          className="text-primary hover:underline"
          data-testid="activity-details-open-runs"
          onClick={() => go(links.runs as DockPointer)}
        >
          {t`Runs`}
        </button>
      )}
    </div>
  );
}

export function ActivityDetailsModalRoot() {
  const open = useActivityDetailsStore((s) => s.open);
  const payload = useActivityDetailsStore((s) => s.payload);
  const setOpen = useActivityDetailsStore((s) => s.setOpen);
  const live = useActivitySpec(payload?.path ?? '', payload?.subject_entity ?? null);
  const receipt = useActivityReceipt();
  const spec =
    live ??
    (receipt && payload && receipt.path === payload.path && (receipt.subject_entity ?? null) === payload.subject_entity
      ? receipt
      : null);
  const elapsedMs = useElapsedMs(open ? spec : null);
  const { t } = useLingui();
  const [terminating, setTerminating] = useState(false);

  const terminate = async (node: NonNullable<typeof live>) => {
    setTerminating(true);
    try {
      const handle = Activity.get(node.path, node.subject_entity ?? null);
      const ended = await handle.cancel(t`Terminated by user`);
      // Show the answer here: this tab may never get the WS frame for it (it stopped watching the subject).
      if (ended) handleActivitySnapshot(ended);
      // Refused: the backend has nothing live at this address, so the row is a leftover — remove it.
      else if (!(await handle.spec())) dropActivity(node.path, node.subject_entity);
      else notify.error({ title: t`Couldn't terminate ${node.label || node.name}`, transient: true });
    } finally {
      setTerminating(false);
    }
  };

  return (
    <Dialog open={open && !!payload} onOpenChange={setOpen}>
      <DialogContent className="max-w-xl" data-testid="activity-details-modal">
        <DialogHeader>
          <DialogTitle className="text-sm font-semibold">{spec ? spec.label || spec.name : payload?.path}</DialogTitle>
          {spec && (
            <p className="text-xs text-muted-foreground" data-testid="activity-details-summary">
              {activityOneLiner(spec)}
              {elapsedMs > 0 && ` · ${humanizeSeconds(elapsedMs / 1000)}`}
            </p>
          )}
          {spec && !isTerminal(spec) && spec.message && (
            <p
              className="truncate text-xs text-muted-foreground"
              title={spec.message}
              data-testid="activity-details-message"
            >
              {spec.message}
            </p>
          )}
          {spec?.subject_entity && (
            <ActivitySubjectLinks subject={spec.subject_entity} onOpen={() => setOpen(false)} />
          )}
        </DialogHeader>
        <div className="max-h-[70vh] overflow-y-auto pe-1">
          {spec ? (
            <ul className="flex flex-col">
              <ActivityRow spec={spec} detail />
            </ul>
          ) : (
            <p className="px-3 py-2 text-xs italic text-muted-foreground">
              <Trans>Nothing is running at this address anymore.</Trans>
            </p>
          )}
        </div>
        {live && !isTerminal(live) && (
          <div className="flex justify-end">
            <Button
              variant="destructive"
              size="sm"
              data-testid="activity-details-terminate"
              disabled={terminating}
              onClick={() => void terminate(live)}
            >
              {t`Terminate`}
            </Button>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
