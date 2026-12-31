import { AUTOMATION_RESULT_KIND, Trigger, TypeId, type AutomationMark } from '@sdk';
import { PAGE_ACCESS_KIND } from '@sdk/apps/page-access';
import { useEffect, useState, type ReactNode } from 'react';
import { KindValue } from '@src/components/value-viewer/KindValue';
import { valueAt } from '@src/components/value-viewer/value-file';

/**
 * A message drawn by the value it carries: its `card.value.json` (`CARD_FILE`), shown in place by that
 * kind's viewer (the generic one else). `fallback` — the message's text — shows while the file is read
 * and when it cannot be. A page's request for access stays its text: a project can bring its own viewer for a
 * kind, and nothing but Flowpad may draw what the person approves (`conversation-app-access`).
 */
export function MessageValueCard({
  localPath,
  fallback,
  foreign,
  automation,
  automationNote,
  onOpenAutomation,
}: {
  localPath: string;
  fallback?: ReactNode;
  /** Another person sent it (`KindValue`). */
  foreign: boolean;
  /** The automation that wrote it. The card of a run says why the person got it, and opens the automation; under any
   *  other value, and under the text, that is said by `automationNote`. */
  automation?: AutomationMark | null;
  automationNote?: ReactNode;
  onOpenAutomation?: () => void;
}) {
  const [shown, setShown] = useState<Awaited<ReturnType<typeof valueAt>>>(null);
  useEffect(() => {
    let current = true;
    setShown(null);
    void valueAt(localPath).then((card) => current && setShown(card));
    return () => {
      current = false;
    };
  }, [localPath]);
  if (!shown || shown.kind === PAGE_ACCESS_KIND)
    return (
      <>
        {fallback}
        {automationNote}
      </>
    );
  const ref =
    automation && shown.kind === AUTOMATION_RESULT_KIND && new TypeId(Trigger.type, automation.trigger_id).toString();
  return (
    <>
      <KindValue
        kind={shown.kind}
        // Said by the message, not by the file: the card was written before anyone knew where it is read.
        value={ref ? { ...(shown.value as object), why: automation.why, automation: ref } : shown.value}
        foreign={foreign}
        onNavigate={(typeId) => {
          if (!onOpenAutomation || typeId !== ref) return false;
          onOpenAutomation();
          return true;
        }}
        testId="message-value-card"
      />
      {!ref && automationNote}
    </>
  );
}
