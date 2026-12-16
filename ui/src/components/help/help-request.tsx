import { useMemo, useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import {
  type FlowMessage,
  isTaskAssignee,
  type Task,
  taskAssignee,
  TaskKind,
  taskReporter,
  type TaskViewer,
} from '@sdk';
import { sendReply } from '@sdk/entities/notifications';
import { Button, buttonVariants } from '@src/components/ui/button';
import { Input } from '@src/components/ui/input';
import { useTaskPeople } from '@src/components/task-bar/task-people';
import { statusFamily, TaskStatus, type TaskStatusFamily } from '@src/components/task-bar/task-utils';
import { useConversationMessages } from '@src/components/conversation/conversation-messages-query';
import {
  indexForms,
  MESSAGE_FORM_TYPE,
  submitFormAnswers,
  type MessageForm,
} from '@src/components/conversation/message-form';
import {
  setTaskStatus,
  TaskMenus,
  TaskOpenChip,
  type TaskPeople,
  TaskStatusSwitch,
  useConversationTasks,
} from '@src/components/conversation/task-it';
import { QuickWorkerButton } from '@src/components/workers/ContextWorkerToolbar';
import type { WorkerType } from '@src/components/workers/worker-types';
import { errorMessage } from '@src/lib/error-message';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { notify } from '@src/notifications';
import { cn } from '@src/lib/utils';

/**
 * A help request moves only by what a person does (the backend's `help_task_status`):
 * the helper's "Fixed — check it" (a form with a `help_result` field) or question (`help_answer`) makes it the
 * asker's turn; the asker's Works closes it, Still happening or an answer gives it back. Chat moves nothing.
 */
const CHECK_FIELD = 'help_result';
const INFO_FIELD = 'help_answer';
const hasField = (form: MessageForm | undefined, id: string) => !!form?.fields.some((f) => f.id === id);
const isHelpForm = (form: MessageForm | undefined) => hasField(form, CHECK_FIELD) || hasField(form, INFO_FIELD);
const WORKS = 'Works';
const STILL = 'Still happening';

type Turn = 'mine' | 'theirs' | 'done';

const finished = (task: Pick<Task, 'status'>) => statusFamily(task.status) === TaskStatus.DONE;

/** Whose move a help task waits on, seen from me: the helper moves while it is open, the asker while it waits. */
export function helpTurn(task: Pick<Task, 'status' | 'assignee_id' | 'assignee'>, me: TaskViewer): Turn {
  if (finished(task)) return 'done';
  const helperTurn = task.status !== TaskStatus.WAITING_REPLY;
  const iAmHelper = isTaskAssignee(task, me);
  return helperTurn === iAmHelper ? 'mine' : 'theirs';
}

/** The conversation's newest help form that nobody answered yet, its last help message, and whether that one
 *  says the fix works. */
function useHelpForms(conversationId: string | null) {
  const messages = useConversationMessages(conversationId);
  return useMemo(() => {
    const { formByMessage, formById, answersByForm, answersByMessage } = indexForms(messages);
    let open: { messageId: string; form: MessageForm; from: FlowMessage } | null = null;
    let last: FlowMessage | null = null;
    for (const fm of messages) {
      const form = fm.id ? formByMessage.get(fm.id) : undefined;
      const answered = fm.id ? answersByMessage.get(fm.id) : undefined;
      const help = isHelpForm(form) || isHelpForm(answered && formById.get(answered.answers.form_id));
      if (help && (!last || String(fm.created_date) >= String(last.created_date))) last = fm;
      if (form && isHelpForm(form) && !answersByForm.get(form.form_id)?.length) {
        if (!open || String(fm.created_date) >= String(open.from.created_date))
          open = { messageId: fm.id, form, from: fm };
      }
    }
    const works = !!last?.id && answersByMessage.get(last.id)?.answers.values[CHECK_FIELD] === WORKS;
    return { open, last, works };
  }, [messages]);
}

const time = (fm: FlowMessage | null) =>
  fm?.created_date
    ? new Date(fm.created_date as unknown as string).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
    : '';

/** The chip beside a conversation's title: whose move it is, and who acted last and when. */
export function HelpTurnChip({ conversationId }: { conversationId: string }) {
  const { t } = useLingui();
  const { me, name } = useTaskPeople();
  const tasks = useConversationTasks(conversationId);
  const help = tasks.find((task) => task.kind === TaskKind.VIBE);
  const { last } = useHelpForms(help ? conversationId : null);
  if (!help) return null;
  const lastLine = last ? `${last.sender_name ?? ''} · ${time(last)}` : '';
  const turn = helpTurn(help, me);
  const other = name(isTaskAssignee(help, me) ? taskReporter(help) : taskAssignee(help));
  const label = turn === 'done' ? t`✓ Request done` : turn === 'mine' ? t`● Your turn` : t`Waiting for ${other}`;
  return (
    <span
      title={lastLine}
      data-testid="help-turn-chip"
      data-turn={turn}
      className={cn(
        'inline-flex shrink-0 items-center gap-1 rounded-full border px-2 py-0.5 text-xs',
        turn === 'mine' && 'border-amber-500/40 text-amber-500',
        turn === 'theirs' && 'text-muted-foreground',
        turn === 'done' && 'border-emerald-500/40 text-emerald-500',
      )}
    >
      {label}
      {lastLine && <span className="text-muted-foreground">· {lastLine}</span>}
    </span>
  );
}

/**
 * The help request's task in one line above the composer: open it, set its status in one click, give it to
 * someone. The person it was asked of also finds the next step there, on their turn: start a worker on it, ask
 * for something missing, or say it is fixed.
 */
export function HelpRequestBar({
  conversationId,
  people,
  onLaunchWorker,
}: {
  conversationId: string;
  people?: TaskPeople;
  /** Start a worker on the request; absent where none can start, or one already has it. */
  onLaunchWorker?: (worker: WorkerType) => void;
}) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const { me, name } = useTaskPeople();
  const tasks = useConversationTasks(conversationId);
  const [asking, setAsking] = useState(false);
  const [question, setQuestion] = useState('');
  const [busy, setBusy] = useState(false);
  const requests = tasks.filter((x) => x.kind === TaskKind.VIBE);
  const asked = requests.filter((x) => isTaskAssignee(x, me));
  const task = asked.find((x) => helpTurn(x, me) === 'mine') ?? asked[0] ?? requests[0];
  const helper = asked.length > 0;
  const turn = task && helpTurn(task, me);
  // Only the helper's note reads the forms, and it has nothing to say on their own turn.
  const { open, works } = useHelpForms(helper && turn !== 'mine' ? conversationId : null);
  if (!task) return null;
  const myTurn = helper && turn === 'mine';
  const asker = name(taskReporter(task));

  const send = async (text: string, form?: MessageForm) => {
    try {
      await sendReply(
        { conversationId },
        text,
        [],
        form
          ? {
              attachment: [
                {
                  attachment_type: 'type_id',
                  data: `${MESSAGE_FORM_TYPE}-${form.form_id}`,
                  prompt_preview: JSON.stringify(form),
                },
              ],
            }
          : undefined,
      );
      return true;
    } catch (e) {
      notify.error({ title: t`Could not send`, message: errorMessage(e, t`Failed to send reply.`) });
      return false;
    }
  };
  /** One press at a time: a double click sends once. */
  const act = async (run: () => Promise<unknown>) => {
    setBusy(true);
    try {
      await run();
    } finally {
      setBusy(false);
    }
  };

  const fixed = () =>
    send(t`Fixed — please check that it works now.`, {
      form_id: crypto.randomUUID(),
      title: t`Does it work now?`,
      fields: [{ id: CHECK_FIELD, label: t`Does it work now?`, type: 'buttons', options: [WORKS, STILL] }],
    });
  const needInfo = async () => {
    const q = question.trim();
    if (!q) return;
    const ok = await send(q, {
      form_id: crypto.randomUUID(),
      title: q,
      fields: [{ id: INFO_FIELD, label: q, type: 'long_text' }],
    });
    if (ok) {
      setQuestion('');
      setAsking(false);
    }
  };
  /** The helper's Done tells the asker; every other change is the task's alone. */
  const setStatus = async (status: TaskStatusFamily) => {
    if (helper && status === TaskStatus.DONE && !(await send(t`Closed this request.`))) return;
    await setTaskStatus(task, status);
  };

  const frame = 'mx-4 mb-2 flex flex-wrap items-center gap-2 rounded-lg border bg-muted/30 px-3 py-1.5 text-sm';
  if (asking && myTurn) {
    return (
      <div className={frame} data-testid="help-request-bar">
        <span className="shrink-0 text-muted-foreground">
          <Trans>Ask {asker}</Trans>
        </span>
        <Input
          autoFocus
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          onKeyDown={(e) => e.key === 'Enter' && !busy && void act(needInfo)}
          placeholder={t`What do you need to know?`}
          className="h-8 min-w-40 flex-1"
          data-testid="help-need-info-input"
        />
        <Button
          data-testid="help-need-info-ask"
          size="sm"
          disabled={busy || !question.trim()}
          onClick={() => void act(needInfo)}
        >
          <Trans>Ask</Trans>
        </Button>
        <Button size="sm" variant="ghost" onClick={() => setAsking(false)}>
          <Trans>Cancel</Trans>
        </Button>
      </div>
    );
  }

  let note = '';
  if (helper && turn === 'theirs') {
    if (!open) note = t`Waiting for ${asker}`;
    else if (hasField(open.form, CHECK_FIELD)) note = t`Waiting for ${asker} to check`;
    else note = t`Waiting for ${asker} to answer`;
  } else if (helper && turn === 'done' && works) note = t`${asker} says it works`;

  return (
    <div className={frame} data-testid="help-request-bar">
      <TaskOpenChip label={t`Task`} onOpen={() => navigation.openDock(task.dockPointer)} testId="help-task-open" />
      <TaskMenus
        task={task}
        people={people}
        status={(readOnly) => (
          <TaskStatusSwitch
            task={task}
            readOnly={readOnly}
            disabled={busy}
            onPick={(status) => void act(() => setStatus(status))}
          />
        )}
      />
      {note && (
        <span className="text-xs text-muted-foreground" data-testid="help-request-note">
          {note}
        </span>
      )}
      {myTurn && (
        <div className="ms-auto flex flex-wrap items-center gap-2">
          {onLaunchWorker && (
            <QuickWorkerButton
              onLaunch={onLaunchWorker}
              variant="name"
              className={buttonVariants({ size: 'sm', variant: 'outline' })}
              testId="help-launch-worker"
            />
          )}
          <Button
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() => setAsking(true)}
            data-testid="help-need-info"
          >
            <Trans>? Need info</Trans>
          </Button>
          <Button size="sm" disabled={busy} onClick={() => void act(fixed)} data-testid="help-fixed">
            <Trans>✓ Fixed — ask {asker} to check</Trans>
          </Button>
        </div>
      )}
    </div>
  );
}

/** What a request asks of me right now, said plainly, with the answer one click away (the 🙋 row). */
export function HelpAsk({ conversationId, task }: { conversationId: string; task: Task }) {
  const { t } = useLingui();
  const { open } = useHelpForms(conversationId);
  const people = useTaskPeople();
  const [busy, setBusy] = useState(false);
  if (!open) return null;
  const name = open.from.sender_name || people.name(taskAssignee(task));
  const answer = async (values: Record<string, string>) => {
    setBusy(true);
    try {
      await submitFormAnswers(conversationId, open.messageId, open.form.form_id, values, []);
    } catch (e) {
      notify.error({ title: t`Could not send`, message: errorMessage(e, t`Failed to send reply.`) });
    } finally {
      setBusy(false);
    }
  };
  if (hasField(open.form, CHECK_FIELD)) {
    return (
      <span className="flex flex-wrap items-center gap-1.5 text-xs" data-testid="help-ask-check">
        <span className="text-foreground">
          <Trans>{name} asks you to check the fix</Trans>
        </span>
        <Button
          size="sm"
          className="h-6 px-2 text-xs"
          disabled={busy}
          onClick={(e) => {
            e.stopPropagation();
            void answer({ [CHECK_FIELD]: WORKS });
          }}
          data-testid="help-answer-works"
        >
          <Trans>✓ Works</Trans>
        </Button>
        <Button
          size="sm"
          variant="outline"
          className="h-6 px-2 text-xs"
          disabled={busy}
          onClick={(e) => {
            e.stopPropagation();
            void answer({ [CHECK_FIELD]: STILL });
          }}
          data-testid="help-answer-still"
        >
          <Trans>Still happening</Trans>
        </Button>
      </span>
    );
  }
  return (
    <span className="text-xs text-foreground" data-testid="help-ask-info">
      <Trans>
        {name} asks: {open.form.title}
      </Trans>
    </span>
  );
}
