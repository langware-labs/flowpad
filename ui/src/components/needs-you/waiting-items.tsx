import { useMemo } from 'react';
import { useLingui } from '@lingui/react/macro';
import { AgenticProcess, Conversation, Invitation, SourceItem, Task, TypeId } from '@sdk';
import { dayAndTime } from '@src/components/calendar-view/calendar-entries';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { DockPointer } from '@src/navigation/DockPointer';
import { useNavigationActions } from '@src/navigation/useDockNavigation';
import type { NeedsYouItem, NeedsYouKind } from './item';
import type { Reminder } from './use-reminders';

/** What a reminder can be about: the list it waits under, and how it opens. */
const ABOUT: Record<string, { kind: NeedsYouKind; dock: (id: string) => DockPointer }> = {
  [AgenticProcess.type]: { kind: 'chats', dock: (id) => DockPointer.forSession(id) },
  [Conversation.type]: { kind: 'messages', dock: (id) => DockPointer.forConversation(id) },
  [Invitation.type]: { kind: 'messages', dock: () => DockPointer.forStreamInbox() },
  [SourceItem.type]: { kind: 'events', dock: (id) => DockPointer.forCalendar(id) },
  [Task.type]: { kind: 'tasks', dock: (id) => DockPointer.forTasks(id) },
};

/** Where what a reminder is about opens; null for a kind of thing this version does not know. */
export function reminderDock(about: string): DockPointer | null {
  const { type, id } = new TypeId(about);
  return ABOUT[type]?.dock(String(id)) ?? null;
}

/** What waits for its reminder, by list, the next one first. A line has the two buttons any other has: the clock
 *  changes the time, Dismiss removes the reminder. */
export function useWaitingItems(reminders: Reminder[], now: Date): Record<NeedsYouKind, NeedsYouItem[]> {
  const { i18n } = useLingui();
  const navigation = useNavigationActions();
  return useMemo(() => {
    const lists: Record<NeedsYouKind, NeedsYouItem[]> = { chats: [], messages: [], events: [], tasks: [] };
    for (const { id, about, name, at, projectId, change, remove } of reminders) {
      const { type, id: aboutId } = new TypeId(about);
      const known = ABOUT[type];
      if (!known) continue;
      const Icon = iconForType(type);
      lists[known.kind].push({
        key: id,
        mark: <Icon className="h-3.5 w-3.5 text-muted-foreground" />,
        projectId,
        name,
        line: '',
        when: dayAndTime(at, now, i18n.locale || undefined),
        open: () => navigation.openDock(known.dock(String(aboutId))),
        answers: [],
        later: change,
        dismiss: remove,
      });
    }
    return lists;
  }, [reminders, now, navigation, i18n.locale]);
}
