/** One calendar entry beside the list: the event card an invite mail shows, with its source and its links. */
import { Trans, useLingui } from '@lingui/react/macro';
import { ExternalLink, MessageSquare, X } from 'lucide-react';
import type { DataDriver, DataSource } from '@sdk';
import { Button } from '@src/components/ui/button';
import { Card } from '@src/components/ui/card';
import { IconWithBadge } from '@src/components/graph-view/icons/IconWithBadge';
import { sourceGlyphs } from '@src/components/data-sources/source-icon';
import { AnswerRow } from '@src/components/ics-viewer/AnswerRow';
import { EventCard } from '@src/components/ics-viewer/IcsViewer';
import { useLocaleInfo } from '@src/contexts/locale-context';
import { openExternal } from '@src/lib/open-external';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { ViewType } from '@src/types/ViewType';
import { isInvitation, isRunning, type CalendarEntry } from './calendar-entries';
import { clearNow, isCleared, useMeetingMarks } from './meeting-marks';
import { ANSWER, eventOf, PARTSTAT } from './entry-event';
import type { FlowEventData } from './event-invite';
import { useAnswerEvent, useNow } from './use-calendar';

interface Props {
  /** Null: the address names an entry that is not stored (it was deleted, or left the window). */
  entry: CalendarEntry | null;
  source: DataSource | undefined;
  spec: DataDriver | undefined;
  onClose: () => void;
  mobile?: boolean;
}

export function CalendarEntryPanel({ entry, source, spec, onClose, mobile }: Props) {
  const { t } = useLingui();
  const answerOwn = useAnswerEvent();
  const { navigation } = useDockNavigation();
  const { dir } = useLocaleInfo();
  const now = useNow();
  useMeetingMarks();
  const close = (
    <button
      type="button"
      onClick={onClose}
      title={t`Close`}
      aria-label={t`Close`}
      className="grid size-6 shrink-0 place-items-center rounded text-muted-foreground hover:bg-accent hover:text-foreground"
      data-testid="calendar-entry-close"
    >
      <X className="size-4" />
    </button>
  );
  if (!entry)
    return (
      <Card className="flex items-start justify-between gap-2 p-5 text-sm" data-testid="calendar-entry-gone">
        <Trans>This entry is no longer on your calendar.</Trans>
        {close}
      </Card>
    );

  const { data } = entry;
  const { Base, Badge } = sourceGlyphs(spec, '');
  const event = eventOf(entry, (name) => t`${name} (you)`);
  // One of Flowpad's own events: made here or invited to here, with the conversation its invitation is in.
  const own = !!spec?.own_events;
  const conversationId = (data as FlowEventData).conversation_id || '';
  const calendar =
    data.calendar || (own ? (data.my_answer ? t`you are invited` : t`your own event`) : t`Main calendar`);
  // An invitation of the person's own, still on, on a calendar that takes answers.
  const canAnswer = isInvitation(entry) && !!spec?.answers_entries && !!source && !source.read_only;
  const provider = spec?.sign_in_title || spec?.title;
  return (
    <div className={mobile ? 'break-words [&_button]:min-h-11 [&_dd]:min-w-0' : undefined} data-testid="calendar-entry" data-entry={entry.id}>
      {mobile && isInvitation(entry) && (
        <span className="mb-2 inline-block rounded-full bg-primary/10 px-3 py-1 text-sm font-medium text-brand-text">
          {data.my_answer === 'accepted' ? t`Going` : t`Invitation`}
        </span>
      )}
      <EventCard
        event={event}
        dir={dir}
        corner={!mobile && close}
        rows={
          <div className="flex gap-3">
            <IconWithBadge Base={Base} Badge={Badge} className="mt-0.5 size-4 shrink-0" />
            <dd>
              <button
                type="button"
                className="text-start hover:underline"
                title={t`See all sources`}
                onClick={() => navigation.openTab(ViewType.DATA_SOURCES)}
                data-testid="calendar-entry-source"
              >
                {source?.name || spec?.title} · {calendar}
              </button>
            </dd>
          </div>
        }
        actions={
          (data.join_url || data.url || conversationId) && (
            <div className="mt-4 flex flex-wrap items-center gap-2">
              {conversationId && (
                <Button
                  onClick={() => navigation.openDock(DockPointer.forConversation(conversationId))}
                  data-testid="calendar-entry-conversation"
                >
                  <MessageSquare />
                  <Trans>Open conversation</Trans>
                </Button>
              )}
              {data.join_url && (
                <Button onClick={() => openExternal(data.join_url!)} data-testid="calendar-entry-join">
                  <Trans>Join meeting</Trans>
                </Button>
              )}
              {data.url && (
                <Button variant="outline" onClick={() => openExternal(data.url!)} data-testid="calendar-entry-open">
                  <ExternalLink />
                  {t`Open in ${provider}`}
                </Button>
              )}
            </div>
          )
        }
      />
      <div className={mobile ? undefined : 'flex flex-wrap items-start justify-between gap-x-2'}>
        <div className="min-w-0">
          {canAnswer && (
            <AnswerRow
              key={entry.id}
              mobile={mobile}
              answer={PARTSTAT[data.my_answer ?? 'none']}
              repeats={!own && event.recurring}
              onAnswer={async (value, wholeSeries) => {
                // An answer to another Flowpad person's invitation also tells the conversation it came in.
                if (own) await answerOwn(source, entry, value);
                else await source.answerItem(entry.id, ANSWER[value], wholeSeries);
              }}
            />
          )}
        </div>
        {/* On now, and still counted as waiting for the person: this takes it out of that count, here only. */}
        {isRunning(entry, now) && !isCleared(entry) && (
          <Button
            variant="ghost"
            size="sm"
            className={mobile ? 'mt-4 w-full' : 'mt-2 text-muted-foreground'}
            title={t`Stop showing this meeting as on now`}
            onClick={() => clearNow(entry)}
            data-testid="calendar-entry-dismiss"
          >
            <Trans>Dismiss</Trans>
          </Button>
        )}
      </div>
      {mobile && <Button variant="outline" className="mt-4 w-full" onClick={onClose}><Trans>Back to calendar</Trans></Button>}
    </div>
  );
}
