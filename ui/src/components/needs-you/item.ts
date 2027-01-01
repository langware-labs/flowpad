import type { ReactNode } from 'react';
import type { Shown } from '@src/components/errors/app-error';

/** The four "needs you" lists: each has a counter, and the counter is the list's length. */
export type NeedsYouKind = 'chats' | 'messages' | 'events' | 'tasks';

/** One answer to an item, as a button. */
export interface NeedsYouAnswer {
  label: string;
  /** What pressing it does, on hover. */
  title?: string;
  /** What it does; none opens the reply box instead ("Rephrase"). */
  run?: () => Promise<unknown>;
}

/** One thing that needs the person, the same for a session, a message, an event and a task. */
export interface NeedsYouItem {
  /** What it is, stable while it is on the list. */
  key: string;
  /** The mark before the name: a status, a channel, a meeting on now. */
  mark: ReactNode;
  projectId?: string | null;
  name: string;
  /** What it is about, in one line. */
  line: string;
  /** When, on the right: "2h ago", "Today 3:00 PM". */
  when: string;
  /** Opens the thing itself. */
  open: () => void;
  /** Its reminder brought it back: on top of its list until it is opened, which calls this first. */
  seen?: () => void;
  answers: NeedsYouAnswer[];
  /** An answer of theirs that was not taken, in place of the answers. */
  problem?: Shown;
  /** Answer in one's own words; none where words are no answer. */
  reply?: (text: string) => Promise<unknown>;
  /** Off the list, back at a time; none where that makes no sense (a meeting on now). */
  later?: (at: Date) => Promise<unknown>;
  /** The latest `later` may be: an event's end, after which it does not come back. */
  laterBefore?: Date;
  /** Off the list; none on the hub, which does not keep what was put off. */
  dismiss?: () => Promise<unknown>;
}
