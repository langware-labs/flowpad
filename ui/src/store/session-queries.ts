import { useEffect, useRef } from 'react';
import { AgenticProcess, ProcessKind, QueryFilter, QueryRequest, SessionStatus, toplog } from '@sdk';
import { ExpressionNode } from '@sdk/FlowSync/query';
import { useEntitiesQuery } from '@sdk/react/hooks';
import { useAfterPrimaryContent } from '@sdk/react/primary-content';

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

/** The "Needs you" rule for one session in hand: the same as the list's query, below. */
export const isOnNeedsYou = (p: AgenticProcess): boolean => !!p.needs_you && !!p.visible;

const NEEDS_YOU = new QueryRequest({
  type: AgenticProcess.type,
  scope: [],
  name: 'sessions:needs-you',
  query: new QueryFilter({ match: { needs_you: true, visible: true } }),
});

/** How many sessions the "Needs you" menu's Recent section lists. */
export const RECENT_SESSIONS = 5;

const RECENT = new QueryRequest({
  type: AgenticProcess.type,
  scope: [],
  name: 'sessions:recent',
  // A chat can run headless (visible=false) and still be an open workspace.
  query: new QueryFilter({
    match: {
      op: '$OR',
      operands: [new ExpressionNode({ visible: true }), new ExpressionNode({ process_type: ProcessKind.Chat })],
    },
    limit: RECENT_SESSIONS,
    order_by: { updated_date: 'desc' },
  }),
});

/** The last sessions anyone touched, in every project, newest first — the "Needs you" menu's Recent section. */
export function useRecentSessions(): AgenticProcess[] {
  return useEntitiesQuery<AgenticProcess>(RECENT).data ?? [];
}

/** Sessions with a turn in flight or a worker starting, in every project. */
export function useRunningSessions(): AgenticProcess[] {
  const started = useAfterPrimaryContent();
  return useEntitiesQuery<AgenticProcess>(RUNNING, { enabled: started }).data ?? [];
}

/** Sessions waiting for their person (`needs_you`), in every project — the "Needs you" badge and menu. */
export function useNeedsYouSessions(): AgenticProcess[] {
  const started = useAfterPrimaryContent();
  const sessions = useEntitiesQuery<AgenticProcess>(NEEDS_YOU, { enabled: started }).data ?? [];
  // toplog `needs_you`: one line when the list's membership or a member's status/recap changes.
  const seen = useRef(new Map<string, string>());
  const on = toplog.isOn('needs_you');
  const key = on ? sessions.map((p) => `${p.id}:${p.status}:${p.recap ? 1 : 0}`).join(',') : '';
  useEffect(() => {
    if (!on) return;
    const now = new Map(sessions.map((p) => [String(p.id), `${p.status} recap=${p.recap ? 'yes' : 'no'}`]));
    const added = [...now].filter(([id, v]) => seen.current.get(id) !== v).map(([id, v]) => `${id.slice(0, 8)}(${v})`);
    const removed = [...seen.current.keys()].filter((id) => !now.has(id)).map((id) => id.slice(0, 8));
    if (added.length || removed.length) toplog.log('needs_you', `list count=${now.size} changed=[${added.join(' ')}] removed=[${removed.join(' ')}]`);
    seen.current = now;
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `key` is the list's identity
  }, [key, on]);
  return sessions;
}
