import { useMemo } from 'react';
import { NeedsYouMark, QueryRequest, type RemindMe } from '@sdk';
import { useEntitiesQuery } from '@src/hooks/entity-hooks';
import type { NeedsYouItem } from './item';

const NONE: NeedsYouMark[] = [];
const ALL = new QueryRequest({ type: NeedsYouMark.type, scope: [], name: 'needs-you:marks', query: {} });

/** What the user put off their lists, by target. */
export type Marks = Map<string, NeedsYouMark>;

export function useMarks(): Marks {
  return useMarksRead().marks;
}

/** The same, and whether they were read: until then nobody knows what was put off. */
export function useMarksRead(): { marks: Marks; read: boolean } {
  const { data = NONE, isSuccess: read } = useEntitiesQuery<NeedsYouMark>(ALL);
  const marks = useMemo(() => new Map(data.map((mark) => [mark.target ?? '', mark])), [data]);
  return { marks, read };
}

/** Dismiss and Later on `target`, as it is now (`basis`): something new about it brings it back. One its reminder
 *  brought back (`marks`) is done with that once it is opened (`seen`). */
export const putOff = (
  marks: Marks,
  target: string,
  basis: string,
  what: Pick<RemindMe, 'name' | 'about'>,
): Required<Pick<NeedsYouItem, 'dismiss' | 'later'>> & Pick<NeedsYouItem, 'seen'> => {
  const mark = marks.get(target);
  return {
    dismiss: () => NeedsYouMark.hide(target, basis),
    later: (at) => NeedsYouMark.remind({ target, basis, at, ...what }),
    seen: mark?.due
      ? () => void mark.delete().catch((err: unknown) => console.error('[needs-you] end of reminder', err))
      : undefined,
  };
};

/** Those a reminder brought back first, the rest as they were. */
export const dueFirst = <T extends NeedsYouItem>(items: T[]): T[] =>
  [...items].sort((a, b) => Number(!!b.seen) - Number(!!a.seen));
