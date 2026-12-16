import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { FSRef } from '@sdk';
import { Trans, useLingui } from '@lingui/react/macro';
import { CalendarDays, ExternalLink, MapPin, Repeat, User, Users, type LucideIcon } from 'lucide-react';
import { Button } from '@src/components/ui/button';
import { Card } from '@src/components/ui/card';
import { useDownloadUrl } from '@src/hooks/use-download-url';
import { useFSRefContent } from '@src/hooks/use-fs-ref-content';
import { openExternal } from '@src/lib/open-external';
import { parseIcs, type IcsEvent } from './parse-ics';

/** "Wed, Dec 2, 2026, 5:00 – 6:30 PM" in the reader's own time zone (or `timeZone` when given). */
function when(event: IcsEvent, locale: string | undefined, timeZone?: string): string {
  const fmt = new Intl.DateTimeFormat(locale, {
    dateStyle: 'full',
    // An all-day date is a calendar day, not an instant: ical.js builds it at local midnight.
    ...(event.allDay ? {} : { timeStyle: 'short', timeZone }),
  });
  // An all-day end is exclusive: its last day is the one before, and a one-day event has nothing after the dash.
  const end = event.allDay ? lastDay(event) : event.end;
  return end ? fmt.formatRange(event.start, end) : fmt.format(event.start);
}

/** The last day of an all-day event that runs over several, else null. */
function lastDay({ start, end }: IcsEvent): Date | null {
  if (!end) return null;
  const last = new Date(end.getFullYear(), end.getMonth(), end.getDate() - 1);
  return last > start ? last : null;
}

/** One fact of the event: its icon, then the text. */
function Row({ icon: Icon, children }: { icon: LucideIcon; children: ReactNode }) {
  return (
    <div className="flex gap-3">
      <Icon className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" />
      {children}
    </div>
  );
}

/** One calendar event. A host that shows more of it (the Calendar page) adds `corner` beside the title, `rows` under
 *  its facts, and its own `actions` in place of the one link. */
export function EventCard({
  event,
  corner,
  rows,
  actions,
  dir = 'auto',
}: {
  event: IcsEvent;
  corner?: ReactNode;
  rows?: ReactNode;
  actions?: ReactNode;
  /** Which way the card reads: by default as its title does; a page of its own passes its locale's. */
  dir?: 'auto' | 'ltr' | 'rtl';
}) {
  const { t, i18n } = useLingui();
  const locale = i18n.locale || undefined;
  const answers: Record<string, string> = {
    accepted: t`Accepted`,
    declined: t`Declined`,
    tentative: t`Maybe`,
    'needs-action': t`Not answered`,
  };
  return (
    <Card dir={dir} className="p-5 text-sm" data-testid="ics-event">
      <div className="flex items-start justify-between gap-2">
        <h2 dir="auto" className="min-w-0 break-words text-lg font-semibold">
          {event.title || <Trans>Untitled event</Trans>}
        </h2>
        {corner}
      </div>
      <dl className="mt-4 space-y-3">
        <Row icon={CalendarDays}>
          <div>
            <dd data-testid="ics-event-when">{when(event, locale)}</dd>
            {event.zone && !event.allDay && (
              <dd className="text-xs text-muted-foreground">
                {when(event, locale, event.zone)} ({event.zone})
              </dd>
            )}
          </div>
        </Row>
        {event.recurring && (
          <Row icon={Repeat}>
            <dd>
              <Trans>Repeats</Trans>
            </dd>
          </Row>
        )}
        {event.location && event.location !== event.link && (
          <Row icon={MapPin}>
            <dd>{event.location}</dd>
          </Row>
        )}
        {event.organizer && (
          <Row icon={User}>
            <dd>
              <Trans>Organized by {event.organizer}</Trans>
            </dd>
          </Row>
        )}
        {event.attendees.length > 0 && (
          <Row icon={Users}>
            <dd>
              <ul className="space-y-1">
                {event.attendees.map((a, i) => (
                  <li key={`${a.name}-${i}`}>
                    {a.name}
                    {answers[a.status] && <span className="text-muted-foreground"> · {answers[a.status]}</span>}
                  </li>
                ))}
              </ul>
            </dd>
          </Row>
        )}
        {rows}
      </dl>
      {event.description && (
        <p dir="auto" className="mt-4 whitespace-pre-wrap break-words text-muted-foreground">
          {event.description}
        </p>
      )}
      {actions ??
        (event.link && (
          <Button className="mt-4" onClick={() => openExternal(event.link!)} data-testid="ics-event-link">
            <ExternalLink />
            <Trans>Open link</Trans>
          </Button>
        ))}
    </Card>
  );
}

/** The events of the iCalendar file `fsRef` names: null while loading; `loadError` / `parseError` / `isMissing` say why not. */
export function useIcsEvents(fsRef: FSRef | null, reloadKey?: string | number) {
  const { content, isLoading, loadError, isMissing } = useFSRefContent(fsRef, { autoSave: false, reloadKey });
  const [events, setEvents] = useState<IcsEvent[] | null>(null);
  const [parseError, setParseError] = useState<string | null>(null);
  const loaded = !!fsRef && !isLoading && !loadError && !isMissing;

  useEffect(() => {
    if (!loaded) return;
    let cancelled = false;
    setParseError(null);
    parseIcs(content)
      .then((found) => !cancelled && setEvents(found))
      .catch((err: unknown) => !cancelled && setParseError(err instanceof Error ? err.message : String(err)));
    return () => {
      cancelled = true;
    };
  }, [loaded, content]);

  return { events, loadError, parseError, isMissing };
}

/** Read-only view of an iCalendar file by path (like DocxViewer): each event it holds, as a card. */
export function IcsViewer({ path }: { path: string }) {
  const { subPath, typeId, revision } = useDownloadUrl(path);
  const fsRef = useMemo(() => (typeId ? new FSRef(subPath, typeId) : null), [subPath, typeId]);
  const { events, loadError, parseError, isMissing } = useIcsEvents(fsRef, revision);

  const error = loadError?.message ?? parseError ?? (!fsRef || isMissing ? path : null);
  if (error) {
    return (
      <div className="m-6 rounded-md border border-destructive bg-destructive/10 p-4 text-sm text-foreground">
        <Trans>Could not open this calendar file: {error}</Trans>
      </div>
    );
  }
  if (events === null) {
    return (
      <div className="p-6 text-sm text-muted-foreground">
        <Trans>Loading…</Trans>
      </div>
    );
  }
  return (
    <div className="h-full overflow-auto bg-background" data-testid="ics-viewer">
      <div className="mx-auto max-w-2xl space-y-4 px-8 py-6">
        {events.length === 0 && (
          <p className="text-sm text-muted-foreground">
            <Trans>This calendar file has no events.</Trans>
          </p>
        )}
        {events.map((event, i) => (
          <EventCard key={i} event={event} />
        ))}
      </div>
    </div>
  );
}

export default IcsViewer;
