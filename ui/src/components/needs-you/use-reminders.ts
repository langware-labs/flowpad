import { useMemo } from 'react';
import { AgenticProcess, ExpressionNode, NeedsYouMark, QueryFilter, QueryRequest, Trigger, TypeId } from '@sdk';
import { useEntitiesQuery } from '@src/hooks/entity-hooks';
import type { Marks } from './use-marks';

const NONE: Trigger[] = [];
const WAITING = new QueryRequest({
  type: Trigger.type,
  scope: [],
  name: 'needs-you:reminders',
  query: new QueryFilter({
    match: new ExpressionNode({
      op: '$AND',
      operands: [
        // The second is what one was stored as while only a session could have a reminder.
        new ExpressionNode({ op: '$IN', operands: ['action.action_type', ['remind', 'remind_process']] }),
        new ExpressionNode({ op: '$IS_NULL', operands: ['ended_reason'] }),
      ],
    }),
  }),
});

/** One waiting "Remind me" (`flow_sdk/builtin/reminder.py`). */
export interface Reminder {
  /** Its trigger's id. */
  id: string;
  /** What it is about: a TypeId. */
  about: string;
  name: string;
  at: Date;
  projectId?: string | null;
  /** Sent into the session then; null where it is about no session. */
  prompt: string | null;
  /** Another time, or prompt. */
  change: (at: Date, prompt?: string) => Promise<void>;
  /** What it is about stays dismissed. */
  remove: () => Promise<void>;
}

/** The waiting reminders, the next one first. */
export function useReminders(marks: Marks): Reminder[] {
  const { data = NONE } = useEntitiesQuery<Trigger>(WAITING);
  return useMemo(
    () =>
      data
        .flatMap((trigger): Reminder[] => {
          const action = trigger.actions.find((a) => a.action_type === 'remind');
          const about = action?.target_type_id;
          if (!about) return [];
          const { id, name } = trigger;
          const mark = [...marks.values()].find((m) => m.reminder === id);
          const prompt = new TypeId(about).type === AgenticProcess.type ? (action.prompt ?? '') : null;
          return [
            {
              id,
              about,
              name,
              prompt,
              at: new Date(trigger.expr ?? ''),
              projectId: trigger.project_id,
              change: (at, words = prompt ?? '') =>
                NeedsYouMark.remind({ target: mark?.target ?? about, basis: mark?.basis, about, name, at, prompt: words }),
              remove: () => Trigger.cancel(id),
            },
          ];
        })
        .sort((a, b) => a.at.getTime() - b.at.getTime()),
    [data, marks],
  );
}
