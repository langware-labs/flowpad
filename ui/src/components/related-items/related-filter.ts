import { AgenticProcess, Conversation, FlowMessage, PrefKey, Project, Shell, Task, Trigger, dataManager } from '@sdk';
import { usePreference } from '@src/hooks/use-preference';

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

/** Where a place keeps the groups it hides. */
const HIDDEN_PREF = {
  automation: PrefKey.RELATED_AUTOMATION_HIDDEN,
  draft: PrefKey.RELATED_DRAFT_HIDDEN,
  task: PrefKey.RELATED_TASK_HIDDEN,
} as const;
export type RelatedPlace = keyof typeof HIDDEN_PREF;

/** Which groups a place's Related lists hide: `startsHidden` until the person chooses, then their choice.
 *  `changed`: it is not what the place starts with. */
export function useRelatedFilter(place: RelatedPlace, startsHidden: readonly RelatedGroup[]) {
  const [chosen, choose] = usePreference<RelatedGroup[] | null>(HIDDEN_PREF[place]);
  const hidden: ReadonlySet<RelatedGroup> = new Set(chosen ?? startsHidden);
  return {
    hidden,
    changed: hidden.size !== startsHidden.length || startsHidden.some((group) => !hidden.has(group)),
    toggle: (group: RelatedGroup) =>
      choose(RELATED_GROUPS.filter((each) => hidden.has(each) !== (each === group))),
    showAll: () => choose([]),
  };
}
