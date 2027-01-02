/**
 * What everything an automation wrote starts with, wherever it is listed or opened:
 * `[⚡ Automations] : [what it does] : [how it ended] : ` and then its name.
 */
import { Fragment } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { FlowMessage, Trigger, TypeId, type AutomationMark, type Conversation } from '@sdk';
import { useEntity } from '@sdk/react/hooks';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { SourceChip } from '@src/components/conversation/channel-attribution';
import { AppStatusChip, useOutcomeWords, WORD_CHIP } from '@src/components/nano-app/AppStatusChip';
import { Badge } from '@src/components/ui/badge';
import { Button } from '@src/components/ui/button';
import { useActionWords } from './automation-words';

/** What a conversation starts with: its newest message's mark, and once a person wrote in it, its automation's with no
 *  outcome (that was the earlier message's). Null for a conversation no automation wrote in. */
export function automationOf(
  latest: FlowMessage | null | undefined,
  first: FlowMessage | null | undefined,
): AutomationMark | null {
  if (latest?.writtenByAutomation) return latest.writtenByAutomation;
  const opened = first?.writtenByAutomation;
  return opened ? { ...opened, status: null } : null;
}

/** The same for one conversation, live. Null for one that is no automation's. */
export function useConversationAutomation(conv: Conversation | null | undefined): AutomationMark | null {
  const latestId = conv?.automationId && conv.latestMessagePointer?.id;
  const firstId = conv?.automationId && conv.conversationMessageIds[0]?.id;
  const { data: latest } = useEntity<FlowMessage>(latestId ? new TypeId(FlowMessage.type, latestId) : null);
  const { data: first } = useEntity<FlowMessage>(firstId ? new TypeId(FlowMessage.type, firstId) : null);
  return automationOf(latest, first);
}

/** Under what an automation wrote: why the person got it, and the way to the automation. */
export function AutomationNote({ why, onOpen }: { why?: string; onOpen: () => void }) {
  const Glyph = iconForType(Trigger.type);
  return (
    <>
      {why && (
        <div className="flex items-baseline gap-2 text-sm" data-testid="message-automation-why">
          <span className="shrink-0 text-xs text-muted-foreground">
            <Trans>Why</Trans>
          </span>
          <span dir="auto">{why}</span>
        </div>
      )}
      <Button
        size="sm"
        className="mb-2 mt-1.5 h-7 self-start px-2.5"
        onClick={onOpen}
        data-testid="message-open-automation"
      >
        <Glyph className="size-4" />
        <Trans>Open the automation</Trans>
      </Button>
    </>
  );
}

/** How it ended, when that is worth a word: a run that went well says nothing. */
const outcomeOf = (mark: AutomationMark) => (mark.status === 'done' ? null : mark.status);

/** Between two chips, and before the name. */
function Colon() {
  return <span className="mx-1 text-muted-foreground">:</span>;
}

/** `closed`: nothing follows on the line, so it does not end with a colon. */
export function AutomationPrefix({ mark, closed = false }: { mark: AutomationMark; closed?: boolean }) {
  const { t } = useLingui();
  const words = useActionWords();
  const action = mark.action && words[mark.action];
  const outcome = outcomeOf(mark);
  const chips = [
    <SourceChip key="source" attribution={{ icon: iconForType(Trigger.type), badge: null, label: t`Automations` }} />,
    action && (
      <Badge key="action" variant="outline" className={WORD_CHIP} data-chip-type="action">
        {action}
      </Badge>
    ),
    outcome && <AppStatusChip key="status" status={outcome} />,
  ].filter(Boolean);
  return (
    <span className="whitespace-nowrap font-normal" data-testid="automation-prefix">
      {chips.map((chip, i) => (
        <Fragment key={i}>
          {i > 0 && <Colon />}
          {chip}
        </Fragment>
      ))}
      {!closed && <Colon />}
    </span>
  );
}

/** On a phone the prefix takes a line of its own, above the name, and how it ended starts the name's line. */
export function PhoneAutomationKind({ mark }: { mark: AutomationMark }) {
  return <AutomationPrefix mark={{ ...mark, status: null }} closed />;
}

export function PhoneAutomationOutcome({ mark }: { mark: AutomationMark }) {
  const outcome = outcomeOf(mark);
  if (!outcome) return null;
  return (
    <>
      <AppStatusChip status={outcome} />
      <Colon />
    </>
  );
}

/** Which kinds (what it does, how it ended) the prefix says with `text` in them, in the person's language: what a search
 *  for that text also means. */
export function useAutomationKinds(text: string): string[] {
  const { t } = useLingui();
  const actions = Object.entries(useActionWords());
  const { done: _, ...outcomes } = useOutcomeWords();
  const has = (word: string) => word.toLowerCase().includes(text.toLowerCase());
  if (!text) return [];
  const all = has(t`Automations`);
  return [...actions.filter(([, word]) => all || has(word)), ...Object.entries(outcomes).filter(([, word]) => has(word))].map(
    ([kind]) => kind,
  );
}
