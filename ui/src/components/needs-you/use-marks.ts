import { useMemo } from 'react';
import { NeedsYouMark, QueryRequest } from '@sdk';
import { useEntitiesQuery } from '@src/hooks/entity-hooks';
import type { NeedsYouItem } from './item';

const NONE: NeedsYouMark[] = [];
const ALL = new QueryRequest({ type: NeedsYouMark.type, scope: [], name: 'needs-you:marks', query: {} });

/** What the user put off their lists, by target. */
export type Marks = Map<string, NeedsYouMark>;

export function useMarks(): Marks {
  const { data = NONE } = useEntitiesQuery<NeedsYouMark>(ALL);
  return useMemo(() => new Map(data.map((mark) => [mark.target ?? '', mark])), [data]);
}

/** Dismiss and Later on `target`, as it is now (`basis`): something new about it brings it back. */
export const putOff = (target: string, basis: string): Required<Pick<NeedsYouItem, 'dismiss' | 'later'>> => ({
  dismiss: () => NeedsYouMark.hide(target, basis),
  later: (at) => NeedsYouMark.hide(target, basis, at),
});
