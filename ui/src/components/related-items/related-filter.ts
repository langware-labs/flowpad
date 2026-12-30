import { useState, useSyncExternalStore } from 'react';
import { AgenticProcess, Conversation, FlowMessage, Project, Shell, Task, Trigger, dataManager } from '@sdk';

/** What the Related list can show or hide. `files` is everything the other groups do not name. */
export type RelatedGroup = 'conversations' | 'sessions' | 'automations' | 'tasks' | 'files' | 'messages' | 'project';

const GROUP_TYPES: Record<RelatedGroup, readonly string[]> = {
  conversations: [Conversation.type],
  sessions: [AgenticProcess.type],
  automations: [Trigger.type],
  tasks: [Task.type],
  files: [],
  messages: [FlowMessage.type],
  project: [Project.type, Shell.type],
};

/** In the order the filter lists them. */
export const RELATED_GROUPS = Object.keys(GROUP_TYPES) as RelatedGroup[];

export function relatedGroupOf(type: string): RelatedGroup {
  if (type.endsWith('_session')) return 'sessions'; // a worker's own transcript (`claude_session`, …)
  return RELATED_GROUPS.find((group) => GROUP_TYPES[group].includes(type)) ?? 'files';
}

/** Every entity type of the hidden groups, for the backend to leave out. */
export function typesOf(hidden: ReadonlySet<RelatedGroup>): string[] {
  const types = dataManager.getAllTypeInfos().map((info) => info.type_name);
  return hidden.size ? types.filter((type) => hidden.has(relatedGroupOf(type))) : [];
}

const storageKey = (place: string) => `flowpad.related.${place}.hidden`;

function readHidden(place: string, startsHidden: readonly RelatedGroup[]): ReadonlySet<RelatedGroup> {
  try {
    const stored = JSON.parse(localStorage.getItem(storageKey(place)) ?? 'null') as unknown;
    if (Array.isArray(stored)) return new Set(RELATED_GROUPS.filter((group) => stored.includes(group)));
  } catch {
    // Unreadable or blocked storage: the place's own choice.
  }
  return new Set(startsHidden);
}

/** Which groups a place's Related list hides: `startsHidden` until the person chooses, then their choice, kept on
 *  this computer. `changed`: it is not what the place starts with. */
export function useRelatedFilter(place: string, startsHidden: readonly RelatedGroup[]) {
  const [hidden, setHidden] = useState(() => readHidden(place, startsHidden));
  const choose = (next: ReadonlySet<RelatedGroup>) => {
    setHidden(next);
    try {
      localStorage.setItem(storageKey(place), JSON.stringify([...next]));
    } catch {
      // The choice still holds for this page.
    }
  };
  return {
    hidden,
    changed: hidden.size !== startsHidden.length || startsHidden.some((group) => !hidden.has(group)),
    toggle: (group: RelatedGroup) =>
      choose(new Set(RELATED_GROUPS.filter((each) => hidden.has(each) !== (each === group)))),
    showAll: () => choose(new Set()),
  };
}

const closedKey = (place: string) => `flowpad.related.${place}.closed`;
const unsaved = new Map<string, boolean>(); // blocked storage: the choice still holds for this page
const watchers = new Set<() => void>();
const watch = (watcher: () => void) => {
  watchers.add(watcher);
  return () => void watchers.delete(watcher);
};
function readClosed(place: string): boolean {
  try {
    return unsaved.get(place) ?? localStorage.getItem(closedKey(place)) === 'true';
  } catch {
    return false;
  }
}

/** Whether the person closed a place's Related panel: one choice for every panel of that place, kept on this computer. */
export function useRelatedClosed(place: string): [boolean, (closed: boolean) => void] {
  const closed = useSyncExternalStore(watch, () => readClosed(place));
  return [
    closed,
    (next) => {
      try {
        localStorage.setItem(closedKey(place), String(next));
      } catch {
        unsaved.set(place, next);
      }
      watchers.forEach((watcher) => watcher());
    },
  ];
}
