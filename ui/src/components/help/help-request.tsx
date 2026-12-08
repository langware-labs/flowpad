import { useMemo, useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { FlowMessage, normalizeEmail, QueryRequest, type Task, TaskKind } from '@sdk';
import { useEntitiesQuery } from '@sdk/react/hooks';
import { sendReply } from '@sdk/entities/notifications';
import { Button } from '@src/components/ui/button';
import { Input } from '@src/components/ui/input';
import { statusFamily, TaskStatus } from '@src/components/task-bar/task-utils';
import { nameFromEmail } from '@src/components/conversation/participant-display';
import { conversationMessagesRequest } from '@src/components/conversation/conversation-messages-query';
import {
  indexForms,
  MESSAGE_FORM_TYPE,
  submitFormAnswers,
  type MessageForm,
} from '@src/components/conversation/message-form';
import { setTaskStatus, useConversationTasks } from '@src/components/conversation/task-it';
import { useMyEmail } from '@src/hooks/use-my-email';
import { errorMessage } from '@src/lib/error-message';
import { notify } from '@src/notifications';
import { cn } from '@src/lib/utils';

/**
 * A help request moves only by what a person does (the backend's `help_task_status`):
 * the helper's "Fixed — check it" (a form with a `help_result` field) or question (`help_answer`) makes it the
 * asker's turn; the asker's Works closes it, Still happening or an answer gives it back. Chat moves nothing.
 */
const CHECK_FIELD = 'help_result';
const INFO_FIELD = 'help_answer';
const isHelpForm = (form: MessageForm | undefined) =>
  !!form?.fields.some((f) => f.id === CHECK_FIELD || f.id === INFO_FIELD);
const WORKS = 'Works';
const STILL = 'Still happening';

type Turn = 'mine' | 'theirs' | 'done';

const finished = (task: Pick<Task, 'status'>) => statusFamily(task.status) === TaskStatus.DONE;

/** Whose move a help task waits on, seen from me: the helper moves while it is open, the asker while it waits. */
export function helpTurn(task: Pick<Task, 'status' | 'assignee' | 'reporter'>, me: string | null): Turn {
  if (finished(task)) return 'done';
  const helperTurn = task.status !== TaskStatus.WAITING_REPLY;
  const iAmHelper = !!me && normalizeEmail(task.assignee) === me;
  return helperTurn === iAmHelper ? 'mine' : 'theirs';
}

const NO_MESSAGES: FlowMessage[] = [];
const NO_CONVERSATION = new QueryRequest({ type: FlowMessage.type, name: 'help-request:no-conversation' });

/** The conversation's messages, and its newest help form that nobody answered yet. */
function useHelpForms(conversationId: string | null) {
  const request = useMemo(
    () => (conversationId ? conversationMessagesRequest(conversationId) : NO_CONVERSATION),
    [conversationId],
  );
  const { data: messages = NO_MESSAGES } = useEntitiesQuery<FlowMessage>(request, { enabled: !!conversationId });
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
    return { open, last };
  }, [messages]);
}

const time = (fm: FlowMessage | null) =>
  fm?.created_date
    ? new Date(fm.created_date as unknown as string).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })
    : '';

/** The chip beside a conversation's title: whose move it is, and who acted last and when. */
export function HelpTurnChip({ conversationId }: { conversationId: string }) {
  const { t } = useLingui();
  const me = useMyEmail();
  const tasks = useConversationTasks(conversationId);
  const help = tasks.find((task) => task.kind === TaskKind.VIBE);
  const { last } = useHelpForms(help ? conversationId : null);
  const forMe = tasks.filter(
    (task) => task.kind !== TaskKind.VIBE && !finished(task) && normalizeEmail(task.assignee) === me,
  );
  const lastLine = last ? `${last.sender_name ?? ''} · ${time(last)}` : '';
  const chips = [];
  if (help) {
    const turn = helpTurn(help, me);
    const other = normalizeEmail(help.assignee) === me ? help.reporter : help.assignee;
    const label =
      turn === 'done' ? t`✓ Request done` : turn === 'mine' ? t`● Your turn` : t`Waiting for ${nameFromEmail(other)}`;
    chips.push(
      <span
        key="help"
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
      </span>,
    );
  }
  if (forMe.length) {
    chips.push(
      <span
        key="tasks"
        data-testid="conversation-tasks-for-me-chip"
        className="inline-flex max-w-[22rem] shrink-0 items-center gap-1 truncate rounded-full border border-amber-500/40 px-2 py-0.5 text-xs text-amber-500"
      >
        {forMe.length === 1 ? t`☑ 1 task for you · ${forMe[0].title}` : t`☑ ${forMe.length} tasks for you`}
      </span>,
    );
  }
  return chips.length ? <>{chips}</> : null;
}

/** "Fixed / Need info / Close" — above the composer, for the person a request was asked of, on their turn. */
export function HelpRequestBar({ conversationId }: { conversationId: string }) {
  const { t } = useLingui();
  const me = useMyEmail();
  const tasks = useConversationTasks(conversationId);
  const [asking, setAsking] = useState(false);
  const [question, setQuestion] = useState('');
  const [busy, setBusy] = useState(false);
  const task = tasks.find(
    (x) => x.kind === TaskKind.VIBE && normalizeEmail(x.assignee) === me && helpTurn(x, me) === 'mine',
  );
  if (!task) return null;
  const asker = nameFromEmail(task.reporter);

  const send = async (text: string, form?: MessageForm) => {
    setBusy(true);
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
  const close = async () => {
    if (await send(t`Closed this request.`)) await setTaskStatus(task, TaskStatus.DONE);
  };

  return (
    <div className="mx-4 mb-2 flex flex-wrap items-center gap-2 text-sm" data-testid="help-request-bar">
      <span className="text-muted-foreground">
        <Trans>{asker} asked you for help</Trans>
      </span>
      {asking ? (
        <>
          <Input
            autoFocus
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && void needInfo()}
            placeholder={t`What do you need to know?`}
            className="h-8 max-w-sm"
            data-testid="help-need-info-input"
          />
          <Button
            data-testid="help-need-info-ask"
            size="sm"
            disabled={busy || !question.trim()}
            onClick={() => void needInfo()}
          >
            <Trans>Ask</Trans>
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setAsking(false)}>
            <Trans>Cancel</Trans>
          </Button>
        </>
      ) : (
        <>
          <Button size="sm" disabled={busy} onClick={() => void fixed()} data-testid="help-fixed">
            <Trans>✓ Fixed — ask {asker} to check</Trans>
          </Button>
          <Button
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() => setAsking(true)}
            data-testid="help-need-info"
          >
            <Trans>? Need info</Trans>
          </Button>
          <Button size="sm" variant="ghost" disabled={busy} onClick={() => void close()} data-testid="help-close">
            <Trans>Close</Trans>
          </Button>
        </>
      )}
    </div>
  );
}

/** What a request asks of me right now, said plainly, with the answer one click away (the 🙋 row). */
export function HelpAsk({ conversationId, task }: { conversationId: string; task: Task }) {
  const { t } = useLingui();
  const { open } = useHelpForms(conversationId);
  const [busy, setBusy] = useState(false);
  if (!open) return null;
  const name = open.from.sender_name || nameFromEmail(task.assignee);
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
  if (open.form.fields.some((f) => f.id === CHECK_FIELD)) {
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
