import { useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import type { Conversation } from '@sdk/entities/conversation';
import type { FlowMessage } from '@sdk/entities/flow-message';
import { authoredBy, senderOf } from '@sdk/models/MessageSender';
import type { IActionSpec } from '@sdk/models/ChannelSpec';
import type { ActionDone, AppAction } from '@sdk/apps/conversation-app';
import type { ConversationAppView } from '@src/components/conversation-app/useConversationApp';
import { ConfirmDialog } from '@src/components/ui/confirm-dialog';
import { Button } from '@src/components/ui/button';
import { InputDialog } from '@src/components/ui/input-dialog';
import { lucideByName } from '@src/lib/lucide-by-name';
import { cn } from '@src/lib/utils';
import { errorMessage } from '@src/lib/error-message';
import { formatTimeAgo } from '@src/utils/format-time-ago';

/** Whether an action is offered in this state of the conversation (`when` defaults to open). */
const offered = (action: IActionSpec, ended: boolean) =>
  (action.when ?? 'open') === 'any' || (action.when ?? 'open') === (ended ? 'ended' : 'open');

const sentAt = (m: FlowMessage) => new Date(m.sent_at ?? m.created_date ?? 0).getTime();

/** The newest MARKED message this account wrote — what an action's `done_mark` reads. A plain comment
 * or an assignment after an approval does not take the approval back, so unmarked messages are skipped. */
function newestOurs(messages: ReadonlyArray<FlowMessage>, selfIds: ReadonlyArray<string | null | undefined>) {
  let newest: FlowMessage | null = null;
  for (const m of messages) {
    if (m.mark && authoredBy(senderOf(m), selfIds) && (!newest || sentAt(m) > sentAt(newest))) newest = m;
  }
  return newest;
}

/**
 * Buttons that are data (`ActionSpec`): the channel's verbs, or a conversation app's. Each asks what it declares
 * (a question, a sentence) before it runs, one runs at a time, and a refusal shows its own words in place.
 */
export function ActionButtons({
  actions,
  run,
  failure: said = null,
  testId = 'conversation-action',
  className,
}: {
  actions: readonly AppAction[];
  run: (action: AppAction, words: string) => Promise<void>;
  /** A failure that came later than the press. */
  failure?: string | null;
  testId?: string;
  className?: string;
}) {
  const { t } = useLingui();
  const [busy, setBusy] = useState<string | null>(null);
  const [refused, setFailure] = useState<string | null>(null);
  const [pending, setPending] = useState<{ action: AppAction; mode: 'confirm' | 'text' } | null>(null);
  const failure = refused ?? said;

  const start = async (action: AppAction, words = '') => {
    setBusy(action.id);
    setFailure(null);
    try {
      await run(action, words);
    } catch (err) {
      setFailure(errorMessage(err, t`${action.label} failed`));
    } finally {
      setBusy(null);
    }
  };

  const ask = (action: AppAction) => {
    if (action.needs_text) setPending({ action, mode: 'text' });
    else if (action.confirm) setPending({ action, mode: 'confirm' });
    else void start(action);
  };
  const close = (open: boolean) => !open && setPending(null);

  return (
    <div className={cn('flex w-full flex-col gap-1', className)}>
      <div className="flex flex-wrap items-center gap-1">
        {actions.map((action) => {
          const { done } = action;
          if (done) {
            const when = formatTimeAgo(done.at ?? '') ?? '';
            const { label } = done;
            return (
              <span
                key={action.id}
                aria-disabled="true"
                data-testid={`${testId}-done-${action.id}`}
                className="inline-flex h-6 items-center gap-1 rounded-md border border-border bg-muted/50 px-2 text-[11px] text-muted-foreground"
              >
                {when ? (
                  <Trans>
                    ✓ {label} · {when}
                  </Trans>
                ) : (
                  <>✓ {label}</>
                )}
              </span>
            );
          }
          const Icon = action.icon_name ? lucideByName(action.icon_name) : null;
          return (
            <Button
              key={action.id}
              variant="outline"
              size="sm"
              onClick={() => ask(action)}
              disabled={busy !== null}
              data-testid={`${testId}-${action.id}`}
              className="h-6 gap-1 px-2 text-[11px]"
            >
              {Icon && <Icon className="h-3 w-3" />}
              {busy === action.id ? <Trans>Working…</Trans> : action.label}
            </Button>
          );
        })}
      </div>
      {failure && (
        // Tinted with a red border; the words stay the foreground colour.
        <p
          role="alert"
          data-testid={`${testId}-error`}
          className="w-full rounded border border-red-500/60 bg-red-500/10 px-2 py-1 text-xs"
        >
          {failure}
        </p>
      )}
      <ConfirmDialog
        open={pending?.mode === 'confirm'}
        onOpenChange={close}
        title={pending?.action.label ?? ''}
        description={pending?.action.confirm ?? ''}
        confirmLabel={pending?.action.label ?? t`Confirm`}
        cancelLabel={t`Cancel`}
        variant={pending?.action.destructive ? 'destructive' : 'default'}
        onConfirm={() => pending && void start(pending.action)}
        testId={`${testId}-confirm`}
      />
      <InputDialog
        open={pending?.mode === 'text'}
        onOpenChange={close}
        title={pending?.action.label ?? ''}
        placeholder={t`Why?`}
        confirmLabel={t`Send`}
        cancelLabel={t`Cancel`}
        onConfirm={(words) => pending && void start(pending.action, words)}
        multiline
        testId={`${testId}-text`}
      />
    </div>
  );
}

/**
 * What a person can do to the whole conversation: its app's toolbar (`conversation-app/`), else its channel's own
 * verbs (`channel_spec.actions`), so a channel's verb never depends on an app. Each action says whether it belongs
 * to an open or an ended conversation. An action whose `done_mark` is the mark on the newest message we sent
 * ("approved") is drawn done instead of as a button.
 */
export function ConversationActions({
  conversation,
  messages = [],
  selfIds = [],
  app,
  onDone,
}: {
  conversation: Conversation;
  /** The conversation's messages, as the view already holds them. */
  messages?: ReadonlyArray<FlowMessage>;
  /** The signed-in account's ids (cloud + local user). */
  selfIds?: ReadonlyArray<string | null | undefined>;
  /** The conversation's app, when it has one. */
  app?: Pick<ConversationAppView, 'shown' | 'press' | 'failure'>;
  onDone?: () => void;
}) {
  const ended = !!conversation.ended_at;
  const toolbar = app?.shown?.toolbar;
  const offers: AppAction[] = (toolbar ?? conversation.channel_spec?.actions ?? []).filter((a) => offered(a, ended));
  if (offers.length === 0 && !app?.failure) return null;
  const ours = newestOurs(messages, selfIds);
  const mark = ours?.mark;
  const actions = offers.map((a) =>
    mark && a.done_mark === mark.key ? { ...a, done: { label: mark.label, at: new Date(sentAt(ours)).toISOString() } } : a,
  );
  return (
    <ActionButtons
      actions={actions}
      className="items-end"
      failure={app?.failure}
      run={async (action, words) => {
        if (toolbar) await app!.press(action, words);
        else await conversation.act(action.id, words);
        onDone?.();
      }}
    />
  );
}

/** The muted line under an ended conversation. The composer stays — a reply may reopen it. */
export function ConversationEndedLine({ endedAt }: { endedAt: string | Date | null | undefined }) {
  if (!endedAt) return null;
  const when = formatTimeAgo(endedAt) ?? '';
  return (
    <p data-testid="conversation-ended" className="text-center text-[11px] text-muted-foreground/70">
      <Trans>Ended · {when}</Trans>
    </p>
  );
}
