import { type AutomationSummary, DataSource, type HeldAnswer, Trigger, type UserWarning } from '@sdk';
import type { NotificationData } from '@src/notifications';

/**
 * One thing that does not work, the same wherever it shows (`docs/errors.md`): a chip where it happens, one card,
 * then its fix or Dismiss. It is worked out from what the app already knows (`errors-of.ts`), never stored: it goes
 * when its cause does.
 */
export interface AppError {
  /** The cause: a sign-in that ran out is one error, however many things wait for it. */
  key: string;
  /** Yellow: not finished, rather than broken. */
  tone: 'red' | 'yellow';
  /** Where it shows, and what its chip says there: "Signed out" on a source, "Failed" on its automation. */
  places: Readonly<Record<Place, string>>;
  /** Its line in the list: what does not work, then what is wrong. */
  name: string;
  line: string;
  /** Its card. */
  title: string;
  why?: string;
  /** Whose sign-in it is: the way to its connection. */
  account?: string;
  since?: string;
  waiting: Waiting[];
  /** It reads through a browser, and that is what is wrong: the card shows its browser's own line, with its fix. */
  browser?: DataSource;
  /** What fixes it, the known way first. */
  fixes: Fix[];
  /** Off the lists; none while it cannot be kept. */
  dismiss?: Dismissal;
  /** The person put it off: a grey chip stays where it happens, off the list and the count. */
  dismissed: boolean;
  /** Counted and listed. Not so: Flowpad's own automations, and one that is off. */
  listed: boolean;
  /** Its technical text, in the details window. */
  details: NotificationData;
}

/** What waits for one error to be fixed. */
export interface Waiting {
  kind: 'source' | 'answer' | 'automation';
  id: string;
  name: string;
  /** "nothing new since then", "sent when fixed", "failed at 7:00 AM". */
  note: string;
  /** The source itself, for its mark. */
  source?: DataSource;
}

export interface Fix {
  label: string;
  /** While it runs, when that is more than a moment: "Waiting for Google…". */
  waits?: string;
  run:
    | { kind: 'sign-in'; provider: string; group?: string; account?: string; source?: DataSource; scopes?: string[] }
    /** Its setup, its check, a read now, its settings. */
    | { kind: 'setup' | 'verify' | 'pull' | 'settings'; source: DataSource }
    | { kind: 'automation'; automation: AutomationSummary; open?: boolean }
    | { kind: 'answer'; source: DataSource; held: HeldAnswer }
    | { kind: 'diagnose' }
    /** What a warning or a logged error offers itself. */
    | { kind: 'warning'; warning: UserWarning }
    | { kind: 'alert'; alert: NotificationData; action: number }
    /** What a page tried and could not do, once more. */
    | { kind: 'again'; work: () => Promise<unknown> };
}

export interface Dismissal {
  /** Hidden until the basis changes, or it worked in between (`NeedsYouMark`). */
  marks?: [target: string, basis: string][];
  /** The answers it held: their events ask again. */
  answers?: { source: DataSource; item: string }[];
  alert?: string;
  warning?: UserWarning;
}

/** Where an error shows: a row by its TypeId, or one of the two things that have none. */
export type Place = string;
export const placeOf = {
  source: (id: string): Place => `${DataSource.type}-${id}`,
  automation: (id: string): Place => `${Trigger.type}-${id}`,
  signIn: (provider: string, group = '', account = ''): Place => `sign-in/${provider}/${group}/${account}`,
  /** An event's answer; a repeating one's is held once for all its dates (`series`). */
  answer: (sourceId: string, item: string): Place => `answer/${sourceId}/${item}`,
  /** Something pressed on an item of a list, which did not go through. */
  tried: (item: string): Place => `tried/${item}`,
};

/** An error at one place, with its chip's words there. */
export interface Shown {
  error: AppError;
  words: string;
}

export const errorAt = (errors: AppError[], place: Place): Shown | null => {
  const error = errors.find((e) => place in e.places);
  return error ? { error, words: error.places[place] } : null;
};

/** What of the app is not an error, but is listed below them: an update, something to tidy. */
export const isInformational = (warning: UserWarning): boolean => warning.diagnosable === false;
