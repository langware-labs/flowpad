import { createContext, memo, type ReactNode, useContext, useEffect, useState } from 'react';
import { dataContext } from '@sdk';
import { useAfterPrimaryContent } from '@sdk/react/primary-content';
import type { CalendarEntry } from '@src/components/calendar-view/calendar-entries';
import { useCloudAuthed } from '@src/hooks/use-cloud-authed';
import { useChatItems } from './chat-items';
import { useEventItems } from './event-items';
import type { NeedsYouItem, NeedsYouKind } from './item';
import { useMessageItems } from './message-items';
import { useTaskItems } from './task-items';
import { type Marks, useMarks } from './use-marks';
import { type Reminder, useReminders } from './use-reminders';
import { useWaitingItems } from './waiting-items';

/** The four lists of what needs the person. A counter is the length of its list, never a number of its own. */
export type NeedsYou = Record<NeedsYouKind, NeedsYouItem[]> & {
  /** The invitations not answered yet, one per repeating event. */
  pendingEvents: CalendarEntry[];
  /** The meetings going on now. */
  running: CalendarEntry[];
  /** What waits for its reminder, by list: shown under it, and not counted. */
  waiting: Record<NeedsYouKind, NeedsYouItem[]>;
  reminders: Reminder[];
};

const NOTHING: NeedsYou = {
  chats: [],
  messages: [],
  events: [],
  tasks: [],
  pendingEvents: [],
  running: [],
  waiting: { chats: [], messages: [], events: [], tasks: [] },
  reminders: [],
};
const NeedsYouContext = createContext<NeedsYou>(NOTHING);

/** What needs the person, as its window computed it (`docs/needs-you.md`). */
export const useNeedsYou = (): NeedsYou => useContext(NeedsYouContext);

/** The reminder that waits on `about` (a TypeId), if one does. */
export const useReminderOf = (about: string): Reminder | undefined =>
  useNeedsYou().reminders.find((reminder) => reminder.about === about);

/**
 * Computes the four lists ONCE for the window, beside the page and after what the page itself needs. The hub shows
 * only the tasks (its "Ask for help"), to whoever is signed in, so nothing else is read there.
 */
export function NeedsYouProvider({ children }: { children: ReactNode }) {
  const [lists, publish] = useState(NOTHING);
  const started = useAfterPrimaryContent();
  const signedIn = useCloudAuthed();
  const onHub = !dataContext.caps.localFiles;
  return (
    <NeedsYouContext.Provider value={lists}>
      {started && !onHub && <Lists publish={publish} />}
      {started && onHub && signedIn && <HubLists publish={publish} />}
      {children}
    </NeedsYouContext.Provider>
  );
}

/** Reads the lists, and shows their total on the app's Dock icon. */
const Lists = memo(function Lists({ publish }: { publish: (lists: NeedsYou) => void }) {
  const marks = useMarks();
  const events = useEventItems(marks);
  const chats = useChatItems(events.now);
  const tasks = useTaskItems(marks, events.now);
  const messages = useMessageItems(marks, events.now, tasks.conversationIds, events.about);
  const reminders = useReminders(marks);
  const waiting = useWaitingItems(reminders, events.now);
  useEffect(() => {
    publish({
      chats,
      messages,
      events: events.items,
      tasks: tasks.items,
      pendingEvents: events.pending,
      running: events.running,
      waiting,
      reminders,
    });
  }, [publish, chats, messages, events, tasks.items, waiting, reminders]);

  const total = chats.length + messages.length + events.items.length + tasks.items.length;
  useEffect(() => {
    (window as unknown as { electronAPI?: { setBadge?: (n: number) => void } }).electronAPI?.setBadge?.(total);
  }, [total]);
  return null;
});

const NO_MARKS: Marks = new Map();
const LOADED_AT = new Date();

/** The hub keeps nothing that was put off, so its tasks are all that wait on the person. */
const HubLists = memo(function HubLists({ publish }: { publish: (lists: NeedsYou) => void }) {
  const { items } = useTaskItems(NO_MARKS, LOADED_AT);
  useEffect(() => publish({ ...NOTHING, tasks: items }), [publish, items]);
  return null;
});
