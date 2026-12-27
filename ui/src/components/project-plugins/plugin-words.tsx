/** What a plugin's codes say to a person. The backend names a reason, a check or a place; the words are here. */
import { i18n } from '@lingui/core';
import { msg, plural, t } from '@lingui/core/macro';
import type { MessageDescriptor } from '@lingui/core';
import type {
  PluginCarryReason,
  PluginCheck,
  PluginFix,
  PluginPart,
  PluginPartKind,
  PluginPlaceId,
  PluginPlaceState,
  PluginRelease,
  PluginReleasePlace,
  PluginStateName,
  PluginSummary,
  PluginTarget,
  PublishedPluginPart,
} from '@sdk';

import flowpadIcon from '@src/assets/flowpad-icon.png';
import { WorkerIcon } from '@src/components/entity-execution-panel/history-row';
import type { ItemState } from '@src/components/items/item-state';
import { cn } from '@src/lib/utils';
import { formatDay } from '@src/utils/format-time-ago';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { GitBranch } from 'lucide-react';

/** Every agent a plugin can be made for, in the order they are always shown. */
export const TARGETS: PluginTarget[] = ['claude', 'codex', 'copilot', 'opencode', 'others'];

const PRODUCTS: Record<Exclude<PluginTarget, 'others'>, string> = {
  claude: 'Claude Code',
  codex: 'Codex',
  copilot: 'Copilot',
  opencode: 'OpenCode',
};

export const targetName = (target: PluginTarget): string => (target === 'others' ? t`Others` : PRODUCTS[target]);

export function TargetIcon({ target, className = 'h-4 w-4' }: { target: PluginTarget; className?: string }) {
  return target === 'others' ? null : <WorkerIcon workerType={target} className={cn(className, 'shrink-0')} />;
}

/** "Codex, OpenCode and Others", in the reader's language. */
export const listOf = (names: string[]): string =>
  // en-GB: "a, b and c", as the app writes it, with no comma before the "and".
  new Intl.ListFormat(i18n.locale.startsWith('en') ? 'en-GB' : i18n.locale || undefined, {
    type: 'conjunction',
  }).format(names);

const targetsOf = (csv: string): string =>
  listOf(
    csv
      .split(',')
      .filter(Boolean)
      .map((x) => targetName(x as PluginTarget)),
  );

// ── parts ──

const KINDS: Record<PluginPartKind | 'agent', MessageDescriptor> = {
  skill: msg`Skill`,
  mcp: msg`MCP server`,
  subagent: msg`Subagent`,
  command: msg`Command`,
  hook: msg`Hook`,
  agent: msg`Agent`,
};

/** A hook's icon is the one of the hooks Flowpad already lists. */
export const partIcon = (kind: string) => iconForType(kind === 'hook' ? 'claude_hook' : kind);
export const kindName = (kind: string): string => i18n._(KINDS[kind as PluginPartKind] ?? KINDS.agent);
/** A command is typed with its slash. */
export const partName = (part: { kind: string; name: string }): string =>
  part.kind === 'command' ? `/${part.name}` : part.name;

export function counted(kind: PluginPartKind, n: number): string {
  switch (kind) {
    case 'skill':
      return plural(n, { one: '# skill', other: '# skills' });
    case 'mcp':
      return plural(n, { one: '# MCP server', other: '# MCP servers' });
    case 'subagent':
      return plural(n, { one: '# subagent', other: '# subagents' });
    case 'command':
      return plural(n, { one: '# command', other: '# commands' });
    case 'hook':
      return plural(n, { one: '# hook', other: '# hooks' });
  }
}

/** "3 skills, 1 MCP server and more": the first two kinds, and whether there is more. */
export function countsLine(counts: PluginSummary['counts']): string {
  const all = (Object.keys(KINDS) as PluginPartKind[]).flatMap((k) => (counts[k] ? [counted(k, counts[k])] : []));
  const shown = all.slice(0, 2).join(', ');
  return all.length > 2 ? t`${shown} and more` : shown || t`Nothing in it yet`;
}

/** Why a part does not reach an agent as it is: what that means, then the reason. */
export function reasonWords(part: PluginPart, target: PluginTarget, reason: PluginCarryReason | null): string[] {
  const agent = targetName(target);
  const name = partName(part);
  switch (reason) {
    case 'no_commands':
      return [t`People ask for it by name instead of typing ${name}.`, t`${agent} plugins hold no commands.`];
    case 'no_subagents':
      return target === 'others'
        ? [t`People on other agents do not get ${name}.`, t`The shared standard has no subagents.`]
        : [t`People on ${agent} do not get ${name}.`, t`${agent} plugins hold no subagents.`];
    case 'servers_in_settings':
      return [t`People on ${agent} add ${name} themselves.`, t`${agent} sets up its servers in its own settings.`];
    case 'no_keys':
      return [
        target === 'others'
          ? t`People on other agents add ${name} themselves.`
          : t`People on ${agent} add ${name} themselves.`,
        t`${name} needs a key, and a plugin has no way to ask for one there.`,
      ];
    case 'directory_refuses_hooks':
      return [
        `${hookRuns(part)} ${t`In ${agent} it does not run.`}`,
        t`The public Codex directory does not take plugins with hooks. Without the hook, people can find the plugin there.`,
      ];
    case 'hooks_are_code':
      return [`${hookRuns(part)} ${t`In ${agent} it does not run.`}`, t`${agent} hooks are code.`];
    case 'hook_names_a_tool':
      return [
        `${hookRuns(part)} ${t`In other agents it does not run.`}`,
        t`It watches one tool by name, which differs per agent.`,
      ];
    case null:
      return [];
  }
}

/** When a hook runs. What it does is its own business: only its event and tool are known. */
export function hookRuns({ event, tool }: { event?: string; tool?: string }): string {
  if (event === 'PreToolUse') return tool ? t`It runs before ${tool}.` : t`It runs before every tool.`;
  if (event === 'PostToolUse') return tool ? t`It runs after ${tool}.` : t`It runs after every tool.`;
  if (event === 'SessionStart') return t`It runs when a session starts.`;
  if (event === 'UserPromptSubmit') return t`It runs on every message.`;
  if (event === 'Stop') return t`It runs when the agent finishes.`;
  return event ? t`It runs on ${event}.` : t`It runs by itself.`;
}

/** The same, in the middle of a line. */
function hookWhen({ event, tool }: { event: string; tool: string }): string {
  if (event === 'PreToolUse') return tool ? t`before ${tool}` : t`before every tool`;
  if (event === 'PostToolUse') return tool ? t`after ${tool}` : t`after every tool`;
  if (event === 'SessionStart') return t`when a session starts`;
  if (event === 'UserPromptSubmit') return t`on every message`;
  if (event === 'Stop') return t`when the agent finishes`;
  return t`on ${event}`;
}

/** "mask-secrets, before send_reply, on Claude Code and Copilot"; a server that runs here says so. */
export function startsWords(part: PublishedPluginPart): string {
  const agents = t`on ${listOf(part.agents.filter((a) => a !== 'others').map(targetName))}`;
  return [part.name, part.kind === 'hook' ? hookWhen(part) : t`a server on your computer`, agents].join(', ');
}

/** What a session starts of it by itself: a hook, and a server with no address of its own. */
export const startsItself = (part: PublishedPluginPart) => part.kind === 'hook' || (part.kind === 'mcp' && !part.host);

/** HELPDESK_KEY as a person says it: "helpdesk key". */
export const keyWords = (name: string): string => name.replace(/_/g, ' ').toLowerCase();

// ── states ──

interface PillWords {
  state: ItemState;
  label: MessageDescriptor;
}

/** A version people can install. */
export const LIVE = msg({ message: 'Live', context: 'a released version' });

const PLUGIN_STATES: Record<PluginStateName, PillWords> = {
  live: { state: 'running', label: LIVE },
  not_released: { state: 'off', label: msg`Not released` },
  releasing: { state: 'starting', label: msg`Releasing` },
  needs_attention: { state: 'attention', label: msg`Needs attention` },
};

const PLACE_STATES: Record<PluginPlaceState, PillWords> = {
  not_accepted: { state: 'error', label: msg`Not accepted` },
  failed: { state: 'error', label: msg`Failed` },
  needs_you: { state: 'attention', label: msg`Needs you` },
  scanning: { state: 'starting', label: msg`Being scanned` },
  running: { state: 'starting', label: msg`Going out` },
  waiting: { state: 'off', label: msg`Waiting` },
  live: { state: 'running', label: LIVE },
  skipped: { state: 'off', label: msg`Not sent` },
};

/** What needs you first. */
const PLACE_ORDER = Object.keys(PLACE_STATES) as PluginPlaceState[];

export const pluginPill = (state: PluginStateName) => ({
  state: PLUGIN_STATES[state].state,
  label: i18n._(PLUGIN_STATES[state].label),
});
export const placePill = (place: PluginReleasePlace) =>
  place.code === 'in_review'
    ? { state: 'starting' as const, label: t`In review` }
    : { state: PLACE_STATES[place.state].state, label: i18n._(PLACE_STATES[place.state].label) };
/** What needs somebody first; once a place refused, that one alone, and the others as they went out. */
export const byUrgency = (places: PluginReleasePlace[]): PluginReleasePlace[] => {
  const rank = places.some(isProblem)
    ? (p: PluginReleasePlace) => (isProblem(p) ? 0 : 1)
    : (p: PluginReleasePlace) => PLACE_ORDER.indexOf(p.state);
  return [...places].sort((a, b) => rank(a) - rank(b));
};
export const isProblem = (place: PluginReleasePlace) => place.state === 'not_accepted' || place.state === 'failed';

/** What needs somebody first, then the released ones, then the ones nobody has yet. */
export const byNeed = (plugins: PluginSummary[]): PluginSummary[] => {
  const rank = (p: PluginSummary) =>
    p.state === 'needs_attention' ? 0 : p.to_fix && p.version ? 1 : p.version ? 2 : 3;
  return [...plugins].sort((a, b) => rank(a) - rank(b) || a.name.localeCompare(b.name));
};

// ── places ──

const PLACES: Record<PluginPlaceId, MessageDescriptor> = {
  github: msg`GitHub`,
  flowpad: msg`Flowpad`,
  claude: msg`Claude directory`,
  codex: msg`Codex directory`,
};

export const placeName = (id: PluginPlaceId): string => i18n._(PLACES[id]);

export function PlaceIcon({ id, className = 'h-4 w-4' }: { id: PluginPlaceId; className?: string }) {
  if (id === 'github') return <GitBranch className={cn(className, 'shrink-0 text-muted-foreground')} />;
  if (id === 'flowpad') return <img src={flowpadIcon} alt="" className={cn(className, 'shrink-0 object-contain')} />;
  return <TargetIcon target={id} className={className} />;
}

/** One place of a release, in a sentence. `people`: how many use it, when Flowpad can say. */
export function placeWords(
  place: PluginReleasePlace,
  release: PluginRelease,
  people: number | null | undefined,
): string {
  const { facts, detail, id } = place;
  const { version } = release;
  const has = facts.has ?? '';
  const still = has ? t`People there still get ${has}.` : t`People there do not get it yet.`;
  switch (place.code) {
    case 'tag':
      return facts.repo ? t`${facts.repo}, tag ${facts.tag}` : t`Tag ${facts.tag}`;
    case 'merge_install_files':
      return t`Merge ${facts.branch} into ${facts.default}. It holds the files people install from.`;
    case 'use':
      if (people == null) return t`In Flowpad's directory`;
      return people ? plural(people, { one: '# person uses it', other: '# people use it' }) : t`Nobody uses it yet`;
    case 'submit':
      return t`Submit it once. After that it picks up each release by itself.`;
    case 'scanning':
      return has ? t`People there get ${has} until the scan is done.` : t`People find it there once the scan is done.`;
    case 'upload':
      return has
        ? t`Upload the file Flowpad made. People there get ${has} until it is reviewed.`
        : t`Upload the file Flowpad made. People find it there once it is reviewed.`;
    case 'in_review':
      return has ? t`People there get ${has} until it is reviewed.` : t`People find it there once it is reviewed.`;
    case 'never_live':
      return id === 'codex'
        ? t`${facts.version} was not uploaded, so people still have ${has}`
        : t`${facts.version} never went live there, so people still have ${has}`;
    case 'said_live':
      return t`People there get ${version}.`;
    case 'said_no':
      return detail ? `${sentence(detail)} ${still}` : still;
    case 'readme_short':
      return `${t`The README has ${facts.words} words, and ${facts.asked} are asked for.`} ${still}`;
    case 'claude_directory':
      return `${sentence(facts.message || facts.title)} ${still}`;
    case 'sign_in':
      return t`Sign in to Flowpad, then try again.`;
    case 'share_project':
      return t`Share the project with people first, then try again.`;
    case 'no_answer':
      return detail || t`Flowpad did not answer.`;
    default:
      return detail;
  }
}

const sentence = (text: string) => (/[.!?]$/.test(text.trim()) ? text.trim() : `${text.trim()}.`);

// ── checks ──

export interface CheckWords {
  title: string;
  sub: string;
}

/** A check that found something, in words. */
export function checkWords({ code, facts }: PluginCheck): CheckWords {
  switch (code) {
    case 'key_in_file':
      return {
        title: t`A key is written in ${facts.file}`,
        sub: t`${facts.server} sends ${facts.name} as plain text. Anyone who installs the plugin can read it.`,
      };
    case 'key_in_text':
      return {
        title: t`A key is written in ${facts.part}`,
        sub: t`${facts.file}, line ${facts.line}. Take it out: anyone who installs the plugin can read it.`,
      };
    case 'nothing_in_it':
      return { title: t`Nothing is in it`, sub: t`Add a skill, a server or another part under Contents.` };
    case 'name_invalid':
      return { title: t`The name does not work`, sub: t`Use lowercase letters, digits, dots and dashes.` };
    case 'not_on_github':
      return { title: t`The project is not on GitHub`, sub: t`People install a plugin from its GitHub repository.` };
    case 'path_leaves':
      return {
        title: t`${facts.part} uses a file that stays behind`,
        sub: t`${facts.path} is not in the plugin, so it is not there for anyone else.`,
      };
    case 'skill_header':
      return { title: t`${facts.skill} does not say what it is`, sub: t`Its SKILL.md is missing: ${facts.missing}.` };
    case 'install_files':
      return {
        title: t`${facts.file} cannot be read`,
        sub: t`People install from it. Fix it or delete it, and a release writes a new one.`,
      };
    case 'no_description':
      return {
        title: t`It does not say what it does`,
        sub: t`Write one line under Settings. People see it before they install.`,
      };
    case 'readme_short':
      return facts.words === '0'
        ? { title: t`There is no README`, sub: t`The Claude directory asks for ${facts.asked} words.` }
        : {
            title: t`The README is too short`,
            sub: t`It has ${facts.words} words. The Claude directory asks for ${facts.asked}.`,
          };
    case 'claude_directory':
      return {
        title: facts.title || facts.message,
        sub: [facts.title ? facts.message : '', facts.fix].filter(Boolean).join(' '),
      };
    case 'no_license':
      return { title: t`There is no license`, sub: t`People cannot tell what they may do with it.` };
    case 'hook_not_everywhere':
      return {
        title: t`${facts.hook} does not run everywhere`,
        sub: `${hookRuns(facts)} ${t`In ${targetsOf(facts.agents)} it does not run.`}`,
      };
    default:
      return { title: code, sub: '' };
  }
}

const PASSED: Record<string, MessageDescriptor> = {
  key_in_file: msg`No key in its servers`,
  key_in_text: msg`No key in its files`,
  nothing_in_it: msg`It has something in it`,
  name_invalid: msg`Its name works everywhere`,
  not_on_github: msg`It is on GitHub`,
  path_leaves: msg`It brings every file it uses`,
  skill_header: msg`Each skill says what it is for`,
  install_files: msg`The files people install from can be read`,
  no_description: msg`It says what it does`,
  readme_short: msg`The README is long enough`,
  no_license: msg`It has a license`,
  hook_not_everywhere: msg`Its hooks run everywhere`,
};
export const passedWords = (code: string): string => (PASSED[code] ? i18n._(PASSED[code]) : code);

export function fixWords({ code, facts }: PluginFix): CheckWords {
  return code === 'readme_short'
    ? { title: t`The README is written`, sub: t`${facts.words} words, from what is in the plugin.` }
    : {
        title: t`The key is out of ${facts.file}`,
        sub: t`Each person is asked for their own ${facts.name} when they install.`,
      };
}

/** Why a release stopped, in words. */
export function stoppedWords({ error, error_code: code }: PluginRelease): string {
  switch (code) {
    case 'stopped':
      return error || t`Flowpad was restarted. Nothing is lost: try again goes on from here.`;
    case 'checks':
      return t`Something new needs fixing first. See Checks.`;
    case 'push_auth':
      return t`GitHub did not let Flowpad in. Sign in to GitHub, then try again.`;
    case 'push_rejected':
      return t`GitHub has changes this computer does not. Pull them, then try again.`;
    default:
      return error;
  }
}

/** A refusal's words, by the code the backend answers with. */
export function refusalWords(code: string, message: string): string {
  switch (code) {
    case 'name_invalid':
      return t`Use lowercase letters, digits, dots and dashes.`;
    case 'exists':
      return t`This project already has a plugin with this name.`;
    case 'already_there':
      return t`This project already uses it.`;
    case 'same_project':
      return t`This is the project that makes it. Pick another one.`;
    case 'busy':
      return t`A release is going out already.`;
    case 'version_taken':
      return t`This version is taken. Close this and open Release again.`;
    case 'not_newest':
      return t`Only the newest version can be withdrawn.`;
    case 'nothing_before':
      return t`There is no earlier version to go back to.`;
    case 'changed_since':
      return t`The file changed since, so it stays as it is.`;
    case 'key_not_kept':
      return t`The key could not be kept in the project's secrets, so it stays in the file. ${message}`;
    case 'key_gone':
      return t`The key is no longer in the project's secrets, so it cannot be put back.`;
    default:
      return message;
  }
}

/** Why the last test run gave no results. */
export function testsWords(error: string): string {
  switch (error) {
    case 'no_cases':
      return t`There is no skill to write a test case for.`;
    case 'no_agent':
      return t`None of its agents is signed in on this computer.`;
    case 'stopped':
      return t`Flowpad was closed while the tests ran. Run them again.`;
    default:
      return error;
  }
}

// ── when ──

const relative = (n: number, unit: Intl.RelativeTimeFormatUnit) =>
  new Intl.RelativeTimeFormat(i18n.locale || undefined, { numeric: 'auto' }).format(n, unit);

function daysAgo(at: Date): number {
  const day = (d: Date) => Math.round(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()) / 86_400_000);
  return day(new Date()) - day(at);
}

/** "just now", "10 minutes ago", "2 hours ago", "yesterday", then the date. */
export function when(iso: string | null | undefined): string {
  if (!iso) return '';
  const at = new Date(iso);
  const minutes = Math.floor((Date.now() - at.getTime()) / 60_000);
  if (minutes < 1) return t`just now`;
  if (minutes < 60) return relative(-minutes, 'minute');
  const days = daysAgo(at);
  if (days === 0) return relative(-Math.floor(minutes / 60), 'hour');
  return days < 7 ? relative(-days, 'day') : dayOf(iso);
}

/** "Today", else the day: "December 2". */
export function dayOf(iso: string | null | undefined): string {
  if (!iso) return '';
  const at = new Date(iso);
  if (daysAgo(at) === 0) return t`Today`;
  if (at.getFullYear() !== new Date().getFullYear()) return formatDay(at) ?? '';
  return at.toLocaleDateString(i18n.locale || undefined, { month: 'long', day: 'numeric' });
}
