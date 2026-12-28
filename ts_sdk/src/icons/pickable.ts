import { humanizeType } from '../utils/humanize';
import { iconTag, resolveIcon } from './resolve';
import type { IconPackSpec } from './types';

/** The lucide icons offered before a search (export names). */
export const COMMON_ICONS: readonly string[] = [
  'Search', 'BookMarked', 'BookOpen', 'Bookmark', 'Star', 'Heart', 'Flag', 'Tag',
  'Folder', 'FolderOpen', 'File', 'FileText', 'FileCode', 'Files', 'Archive',
  'Code', 'Terminal', 'Bug', 'Wrench', 'Hammer', 'Settings', 'Cog',
  'GitBranch', 'GitMerge', 'GitPullRequest', 'Github',
  'Rocket', 'Zap', 'Flame', 'Sparkles', 'Wand2', 'Lightbulb', 'Brain',
  'MessageSquare', 'MessagesSquare', 'Send', 'Mail', 'Bell',
  'Eye', 'Shield', 'Lock', 'Key', 'AlertTriangle', 'CircleAlert',
  'Check', 'CheckCircle', 'ListChecks', 'ListTodo', 'ClipboardList',
  'Play', 'Repeat', 'RefreshCw', 'Clock', 'Calendar', 'Timer',
  'Database', 'Server', 'Cloud', 'Globe', 'Link', 'Paperclip',
  'Pencil', 'Eraser', 'Trash2', 'Scissors', 'Layers', 'Package',
] as const;

/** The group `COMMON_ICONS` stand in; every other group is a pack. */
export const COMMON_GROUP = 'common';

/** One icon a person can pick. */
export interface PickableIcon {
  /** What picking it stores: a lucide export name (`Rocket`), or a pack icon's tag (`brands.slack`). */
  value: string;
  /** What `value` draws. Two values with one tag are one icon. */
  tag: string;
  name: string;
  /** What a search matches, in lower case. */
  words: string;
  /** Where it stands before a search; without one, only a search finds it. */
  group?: string;
}

/** The tag a stored value draws. */
export function iconValueTag(value: string, packs: IconPackSpec[]): string {
  const res = resolveIcon(value, packs);
  return 'tag' in res ? res.tag : value;
}

/** A pack somebody made (a project's, the person's own), not one Flowpad ships. */
const isMade = (pack: IconPackSpec) => !!pack.base?.startsWith('icon-packs/');

/**
 * Every icon there is to pick, once each: made packs, the common lucide icons, the shipped packs, then `lucide` — the
 * names the caller can draw, since lucide's own list comes with the app and not with the SDK.
 * A lucide name a pack answers for (`Slack` draws `brands.slack`) is that pack's icon, not a second one.
 */
export function pickableIcons(packs: IconPackSpec[], lucide: readonly string[] = []): PickableIcon[] {
  const found = new Map<string, PickableIcon>();
  const add = (icon: PickableIcon) => {
    if (!found.has(icon.tag)) found.set(icon.tag, icon);
  };
  const addLucide = (name: string, group?: string) =>
    add({ value: name, tag: iconValueTag(name, packs), name, words: `${name} ${iconTag(name)}`.toLowerCase(), group });
  const addPack = ({ kind, icons }: IconPackSpec) =>
    icons?.forEach((spec) => {
      const tag = `${kind}.${spec.kind}`;
      const name = spec.title || humanizeType(spec.kind);
      add({ value: tag, tag, name, words: [name, tag, ...(spec.aliases ?? [])].join(' ').toLowerCase(), group: kind });
    });

  packs.filter(isMade).forEach(addPack);
  COMMON_ICONS.forEach((name) => addLucide(name, COMMON_GROUP));
  packs.filter((pack) => !isMade(pack)).forEach(addPack);
  lucide.forEach((name) => addLucide(name));
  return [...found.values()];
}
