/** One calendar entry beside the list: the event card an invite mail shows, with its source and its links. */
import { Trans, useLingui } from '@lingui/react/macro';
import { ExternalLink, X } from 'lucide-react';
import type { DataDriver, DataSource } from '@sdk';
import { Button } from '@src/components/ui/button';
import { Card } from '@src/components/ui/card';
import { IconWithBadge } from '@src/components/graph-view/icons/IconWithBadge';
import { localZone } from '@src/components/automations/time-zone';
import { sourceGlyphs } from '@src/components/data-sources/source-icon';
import { AnswerRow } from '@src/components/ics-viewer/AnswerRow';
import { EventCard } from '@src/components/ics-viewer/IcsViewer';
import type { IcsEvent } from '@src/components/ics-viewer/parse-ics';
import { useLocaleInfo } from '@src/contexts/locale-context';
import { openExternal } from '@src/lib/open-external';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { ViewType } from '@src/types/ViewType';
import { attendeeName, isInvitation, type CalendarEntry } from './calendar-entries';

/** A calendar answer in the event card's words (RFC 5545 PARTSTAT). */
const PARTSTAT = { none: 'needs-action', accepted: 'accepted', maybe: 'tentative', declined: 'declined' } as const;
/** The answer row's words, as a calendar entry keeps them. */
const ANSWER = { accepted: 'accepted', tentative: 'maybe', declined: 'declined' } as const;

interface Props {
  /** Null: the address names an entry that is not stored (it was deleted, or left the window). */
  entry: CalendarEntry | null;
  source: DataSource | undefined;
  spec: DataDriver | undefined;
  onClose: () => void;
}

export function CalendarEntryPanel({ entry, source, spec, onClose }: Props) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const { dir } = useLocaleInfo();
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
  const event: IcsEvent = {
    title: data.title ?? '',
    start: entry.start,
    end: entry.end,
    allDay: !!data.all_day,
    // Said only when it was written in another zone than the reader's.
    zone: data.timezone && data.timezone !== localZone() ? data.timezone : null,
    location: data.location ?? '',
    description: data.text ?? '',
    link: data.join_url || null,
    organizer: data.organizer ? attendeeName(data.organizer) : '',
    attendees: (data.attendees ?? []).map((p) => {
      const name = attendeeName(p);
      return { name: p.me ? t`${name} (you)` : name, status: PARTSTAT[p.answer ?? 'none'] };
    }),
    recurring: !!data.series,
    method: '',
  };
  const calendar = data.calendar || t`Main calendar`;
  // An invitation of the person's own, still on, on a calendar that takes answers.
  const canAnswer = isInvitation(entry) && !!spec?.answers_entries && !!source && !source.read_only;
  const provider = spec?.sign_in_title || spec?.title;
  return (
    <div data-testid="calendar-entry" data-entry={entry.id}>
      <EventCard
        event={event}
        dir={dir}
        corner={close}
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
          (data.join_url || data.url) && (
            <div className="mt-4 flex flex-wrap items-center gap-2">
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
      {canAnswer && (
        <AnswerRow
          key={entry.id}
          answer={PARTSTAT[data.my_answer ?? 'none']}
          onAnswer={async (value) => {
            await source.answerItem(entry.id, ANSWER[value]);
          }}
        />
      )}
    </div>
  );
}
