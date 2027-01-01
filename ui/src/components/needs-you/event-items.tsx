import { useMemo } from 'react';
import { useLingui } from '@lingui/react/macro';
import { CalendarDays } from 'lucide-react';
import { DataSource, NeedsYouMark, SourceItem } from '@sdk';
import {
  attendeeName,
  type CalendarEntry,
  dayAndTime,
  formatter,
  minutesLeft,
  nearDay,
  othersOn,
  type Unanswered,
} from '@src/components/calendar-view/calendar-entries';
import { clearNow } from '@src/components/calendar-view/meeting-marks';
import { NowChip } from '@src/components/calendar-view/run-rows';
import { heldFor } from '@src/components/errors/errors-of';
import { useErrors } from '@src/components/errors/ErrorsProvider';
import { useAnswerEvent, useCalendarSources, useMeetingsSoon } from '@src/components/calendar-view/use-calendar';
import { openExternal } from '@src/lib/open-external';
import { DockPointer } from '@src/navigation/DockPointer';
import { useNavigationActions } from '@src/navigation/useDockNavigation';
import type { NeedsYouAnswer, NeedsYouItem } from './item';
import { dueFirst, putOff, type Marks } from './use-marks';

const plain = (type: string, id: string) => `${type}-${id}`;
const clock = (at: Date) => `${at.getHours()}:${at.getMinutes()}`;

/** How an unanswered event is put off: a repeating one with every date, for as long as its hours stay. */
const markOf = ({ entry, repeats }: Unanswered): [target: string, basis: string] =>
  repeats
    ? [`${plain(DataSource.type, entry.sourceId)}/${entry.data.series}`, `${clock(entry.start)}-${clock(entry.end)}`]
    : [plain(SourceItem.type, entry.id), `${entry.data.start}/${entry.data.end}`];

/**
 * The events that need the person: a meeting going on now, and every invitation they have not answered that is not
 * over. A repeating one with several dates to answer is one item, answered for all of them.
 */
export function useEventItems(marks: Marks) {
  const { t, i18n } = useLingui();
  const navigation = useNavigationActions();
  const { sources, specFor } = useCalendarSources();
  const answerFor = useAnswerEvent();
  const { unanswered, running, now } = useMeetingsSoon();
  const { errors } = useErrors();

  return useMemo(() => {
    const locale = i18n.locale || undefined;
    const time = (at: Date) => formatter(locale, { timeStyle: 'short' }).format(at);
    /** The answer already pressed: not taken, or on its way. */
    const heldOf = ({ entry }: Unanswered) =>
      heldFor(
        errors,
        sources.find((s) => s.id === entry.sourceId),
        entry,
      );
    const answersTo = ({ entry, repeats }: Unanswered): NeedsYouAnswer[] => {
      const source = sources.find((s) => s.id === entry.sourceId);
      if (heldFor(errors, source, entry)) return [];
      const answer = answerFor(entry, source, source && specFor(source.provider));
      if (!answer) return [];
      return [
        { label: t`Yes`, run: () => answer('accepted', repeats) },
        { label: t`No`, run: () => answer('declined', repeats) },
        { label: t`Maybe`, run: () => answer('tentative', repeats) },
      ];
    };
    const common = (entry: CalendarEntry) => ({
      key: entry.id,
      name: entry.data.title || t`Untitled event`,
      open: () => navigation.openDock(DockPointer.forCalendar(entry.id)),
    });

    const onNow = (entry: CalendarEntry): NeedsYouItem => {
      const waits = unanswered.find((u) => u.entry.id === entry.id);
      const others = othersOn(entry.data);
      const left = minutesLeft(entry, now);
      const link = entry.data.join_url;
      return {
        ...common(entry),
        mark: <NowChip />,
        line: others ? t`On now with ${others}: ${left} minutes left.` : t`On now: ${left} minutes left.`,
        when: t`until ${time(entry.end)}`,
        answers: [
          ...(link ? [{ label: t`Join`, title: link, run: () => Promise.resolve(openExternal(link)) }] : []),
          ...(waits ? answersTo(waits) : []),
        ],
        problem: (waits && heldOf(waits)?.problem) || undefined,
        dismiss: async () => {
          if (waits) await NeedsYouMark.hide(...markOf(waits));
          clearNow(entry);
        },
      };
    };

    const invitation = (waits: Unanswered): NeedsYouItem => {
      const { entry, repeats } = waits;
      const { organizer, attendees } = entry.data;
      const host = organizer && !organizer.me ? attendeeName(organizer) : '';
      const others = othersOn({
        ...entry.data,
        organizer: null,
        attendees: attendees?.filter((p) => p.address !== organizer?.address),
      });
      const invites = host
        ? others
          ? t`${host} invites you, with ${others}.`
          : t`${host} invites you.`
        : others
          ? t`You are invited, with ${others}.`
          : t`You are invited.`;
      const item = common(entry);
      const [target, basis] = markOf(waits);
      return {
        ...item,
        mark: (
          <span className="flex" title={t`Not answered`}>
            <CalendarDays className="h-3.5 w-3.5 text-sky-500" />
          </span>
        ),
        line: repeats ? `${invites} ${t`It repeats: your answer is for all its dates.`}` : invites,
        when: entry.data.all_day ? nearDay(entry.start, now, locale) : dayAndTime(entry.start, now, locale),
        answers: answersTo(waits),
        problem: heldOf(waits)?.problem,
        ...putOff(marks, target, basis, { name: item.name, about: plain(SourceItem.type, entry.id) }),
        // A repeating one is asked again with its next date.
        laterBefore: repeats ? undefined : entry.end,
      };
    };

    const waiting = unanswered.filter((waits) => {
      const [target, basis] = markOf(waits);
      return !marks.get(target)?.hides(basis, now);
    });
    const live = new Set(running.map((entry) => entry.id));
    return {
      items: [...running.map(onNow), ...dueFirst(waiting.filter(({ entry }) => !live.has(entry.id)).map(invitation))],
      /** The unanswered ones of the list, for the Calendar page's own menu. */
      pending: waiting.map(({ entry }) => entry),
      running,
      now,
      /** Everything the list is about, put off or not: a message about one of them is not listed again. */
      about: [...running, ...unanswered.map(({ entry }) => entry)],
    };
  }, [unanswered, running, now, marks, sources, specFor, answerFor, errors, navigation, t, i18n.locale]);
}
