import { AgenticProcess, QueryFilter, QueryRequest, SessionStatus } from '@sdk';
import { useEntitiesQuery } from '@sdk/react/hooks';

/**
 * Live, cross-project lists of sessions, read straight from their saved status. The backend
 * decides every value; these only ask for the rows. `$OR` of `$EQ` (not `$IN`): the client-side
 * data_op re-validator evaluates `$IN` only in its array-field form, so a scalar `$IN` would drop
 * live membership updates.
 */
function eqAny(field: string, values: readonly string[]) {
  return { op: '$OR' as const, operands: values.map((value) => ({ op: '$EQ' as const, operands: [field, value] })) };
}

const RUNNING = new QueryRequest({
  type: AgenticProcess.type,
  scope: [],
  name: 'sessions:running',
  query: new QueryFilter({ match: eqAny('status', [SessionStatus.WORKING, SessionStatus.STARTING]) }),
});

const NEEDS_YOU = new QueryRequest({
  type: AgenticProcess.type,
  scope: [],
  name: 'sessions:needs-you',
  query: new QueryFilter({ match: { needs_you: true, visible: true } }),
});

/** Sessions with a turn in flight or a worker starting, in every project. */
export function useRunningSessions(): AgenticProcess[] {
  return useEntitiesQuery<AgenticProcess>(RUNNING).data ?? [];
}

/** Sessions waiting for their person (`needs_you`), in every project — the "Needs you" badge and menu. */
export function useNeedsYouSessions(): AgenticProcess[] {
  return useEntitiesQuery<AgenticProcess>(NEEDS_YOU).data ?? [];
}
