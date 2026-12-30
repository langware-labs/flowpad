import type { ReactNode } from 'react';

/** The four "needs you" lists: each has a counter, and the counter is the list's length. */
export type NeedsYouKind = 'chats' | 'messages' | 'events' | 'tasks';

/** One answer to an item, as a button. */
export interface NeedsYouAnswer {
  label: string;
  /** What pressing it does, on hover. */
  title?: string;
  /** The main one, filled. */
  main?: boolean;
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
  /** What the name does, on hover. */
  openTitle: string;
  open: () => void;
  answers: NeedsYouAnswer[];
  /** Answer in one's own words; none where words are no answer. */
  reply?: (text: string) => Promise<unknown>;
  /** Off the list, back at a time; none where that makes no sense (a meeting on now). */
  later?: (at: Date) => Promise<unknown>;
  /** Off the list; none on the hub, which does not keep what was put off. */
  dismiss?: () => Promise<unknown>;
}
