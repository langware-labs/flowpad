import {
  Conversation,
  FlowMessage,
  FlowMessageKind,
  QueryFilter,
  QueryRequest,
  RemoteWorkerSession,
  RemoteWorkerSessionStatus,
  SessionReplyPolicy,
  TypeId,
  isSessionTerminal,
} from '@sdk';
import { Trans, useLingui } from '@lingui/react/macro';
import { ArrowLeft, CircleCheck, CircleX, PlugZap, Radio } from 'lucide-react';
import { useCallback, useMemo, useState, type ReactNode } from 'react';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { Button } from '@src/components/ui/button';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@src/components/ui/select';
import { MessageComposer } from '@src/components/conversation/MessageComposer';
import { SessionEventLine } from '@src/components/conversation/SessionEventLine';
import { LiveSessionActivity, OpenSessionChatButton } from '@src/components/conversation/LiveSessionActivity';
import { useAuth, useEntitiesQuery } from '@sdk/react/hooks';
import { authoredBy, senderOf } from '@sdk/models/MessageSender';
import { useLocalUser } from '@src/components/conversation/useLocalUser';
import { useMarkLatestRead } from '@src/components/conversation/useMarkLatestRead';
import { useEntity } from '@src/hooks/entity-hooks/useEntity';
import { FileDropZone } from '@src/components/conversation/file-drop';
import { LatestScroll } from '@src/components/conversation/LatestScroll';
import { MarkdownView } from '@src/components/markdown-view';
import { TurnKindTicks, useTurnKindLabels } from './TurnKinds';
import { useApproveLiveSession } from './useApproveLiveSession';
import { SessionRoleBadge } from './SessionRoleBadge';
import {
  failedPromptOf,
  pendingPromptOf,
  promptTextOf,
  resultTextOf,
  turnOf,
  sessionTitle,
} from '@src/components/conversation/session-turns';
import { isPromptMessage } from '@src/components/conversation/attachment-actions/prompt-attachment';
import { sessionRole } from '@src/hooks/useConversationSessions';
import { useRetryFailedPrompt } from '@src/components/conversation/useRetryFailedPrompt';
import { ConversationHeaderSession } from '@src/components/conversation/ConversationHeaderSession';
import { buildMessageStartPrompt } from '@src/components/conversation/prompt-building';
import { useConversation } from '@src/components/conversation/useConversation';

/**
 * Client-side resolver seam for the live-session state: today it's the watched
 * entity row (message-borne snapshots + the host's own writes both land
 * there). The optional hub real-time channel plugs in behind this hook.
 */
export function useLiveSession(sessionId: string) {
  const sessionTypeId = useMemo(() => {
    try {
      return new TypeId(RemoteWorkerSession.type, sessionId);
    } catch {
      return null;
    }
  }, [sessionId]);
  return useEntity<RemoteWorkerSession>(sessionTypeId, { watch: true });
}

/** What marks a turn's text by its kind: a prompt, a shell command, a script. */
const TURN_GLYPH: Record<string, string> = { prompt: '❯', command: '$', control: 'ƒ' };

/** Guest-facing status line per lifecycle state. */
function statusLine(status: string | undefined, hostName: string, kinds: string): ReactNode {
  switch (status) {
    case RemoteWorkerSessionStatus.DRAFT:
      return <Trans>Requesting access to {hostName}'s machine…</Trans>;
    case RemoteWorkerSessionStatus.PENDING:
      return <Trans>Waiting for {hostName} to approve the live session…</Trans>;
    case RemoteWorkerSessionStatus.RUNNING:
      return <Trans>Working on {hostName}'s machine…</Trans>;
    case RemoteWorkerSessionStatus.IDLE:
      // With more than prompts approved, the line says what the host allowed.
      return kinds ? (
        <Trans>
          Connected to {hostName}'s machine · {kinds}
        </Trans>
      ) : (
        <Trans>Connected to {hostName}'s machine.</Trans>
      );
    case RemoteWorkerSessionStatus.ERROR:
      return <Trans>Connected to {hostName}'s machine — the last prompt failed.</Trans>;
    case RemoteWorkerSessionStatus.DECLINED:
      return <Trans>{hostName} declined the live session.</Trans>;
    case RemoteWorkerSessionStatus.ENDED:
      return <Trans>The live session has ended.</Trans>;
    default:
      return <Trans>status: {status ?? 'unknown'}</Trans>;
  }
}

/**
 * The message ⋮ menu's "start a worker on this message", offered in the live
 * session: a local session that starts at the session's latest message.
 */
function SessionOnLatestMessage({ conversationId, messageId }: { conversationId: string; messageId: string }) {
  const { conversation, task } = useConversation(conversationId);
  const buildPrompt = useCallback(
    () =>
      buildMessageStartPrompt(new TypeId(Conversation.type, conversationId), new TypeId(FlowMessage.type, messageId)),
    [conversationId, messageId],
  );
  return (
    <ConversationHeaderSession
      conversation={conversation ?? null}
      task={task}
      buildPrompt={buildPrompt}
      testIdPrefix="live-session"
    />
  );
}

/**
 * The live-session surface — the same Prompt/PromptCompletion FlowMessages the
 * conversation groups away, rendered as a terminal-style exchange ("I am
 * working on the other side"). The GUEST types prompts and watches; the HOST
 * gets the pinned amber control header (Approve/Decline,
 * Disconnect, standing-permission toggles).
 */
export function LiveSessionView({ sessionId }: { sessionId: string }) {
  // Host/guest ids are CLOUD ids (host_user_id is stamped from the roster /
  // sender cloud identity), so compare against cloudUser, not the local
  // bootstrap user — otherwise the host is misread as a guest.
  const { t } = useLingui();
  const { cloudUser } = useAuth();
  const { localUser } = useLocalUser();
  const { navigation: dockNavigation } = useDockNavigation();
  const { data: session, refetch } = useLiveSession(sessionId);
  const [busy, setBusy] = useState<string | null>(null);

  const conversationId = session?.conversation_id ?? null;
  const messagesRequest = useMemo(
    () =>
      new QueryRequest({
        type: FlowMessage.type,
        scope: [],
        name: `live-session:${sessionId}`,
        query: new QueryFilter({
          match: {
            op: '$AND',
            operands: [{ op: '$EQ', operands: ['remote_worker_session_id', sessionId] }],
          } as Record<string, unknown>,
          order_by: { created_date: 'asc' },
        }),
      }),
    [sessionId],
  );
  const { data: messages = [] } = useEntitiesQuery<FlowMessage>(messagesRequest, {
    enabled: !!sessionId,
  });
  // Session replies count as unread on the conversation; reading them here clears it, the same
  // rule as the conversation view (which hides them).
  useMarkLatestRead(messages[messages.length - 1], cloudUser?.id, localUser?.id);

  // The session is named after its first prompt (a session opened before any
  // prompt starts with its `requested` line, which names nothing). Memoized: the
  // scan reads every message's attachments, on a list that grows.
  const firstPrompt = useMemo(() => messages.find((m) => isPromptMessage(m)) ?? null, [messages]);

  const { approve, picker: approvePicker } = useApproveLiveSession();
  const [unticked, setUnticked] = useState<string[]>([]);
  const { line: kindsLine } = useTurnKindLabels();
  const retryFailedPrompt = useRetryFailedPrompt();
  // The prompt the host failed to run and nothing answered since — its failed line offers Retry.
  const failed = useMemo(() => failedPromptOf(messages), [messages]);
  // A prompt nothing answered yet is running — read from the messages, since the
  // guest's mirror never learns RUNNING (nothing is sent when a turn starts).
  const pendingPrompt = useMemo(() => pendingPromptOf(messages), [messages]);

  const runAction = useCallback(
    async (verb: string, fn: () => Promise<void>) => {
      setBusy(verb);
      try {
        await fn();
        await refetch?.();
      } finally {
        setBusy(null);
      }
    },
    [refetch],
  );

  if (!session) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        <Trans>Loading live session…</Trans>
      </div>
    );
  }

  const role = sessionRole(session, cloudUser?.id);
  const isHost = role === 'host';
  // Someone else in the conversation (a ticket's teammate): reads the session, acts on nothing in it.
  const observing = role === 'observer';
  const status = session.status as RemoteWorkerSessionStatus | undefined;
  // What the guest asked to run and what the host leaves ticked; then what was approved.
  const asked = session.askableTurnKinds;
  const ticked = asked.filter((k) => !unticked.includes(k));
  const approvedKinds = session.effectiveTurnKinds;
  const approvedKindsLine = approvedKinds.length > 1 ? kindsLine(approvedKinds) : '';
  const terminal = isSessionTerminal(status);
  // "idle" reads as nothing going on; the session is waiting for the next prompt.
  const statusLabel = status === RemoteWorkerSessionStatus.IDLE ? t`waiting for input` : status;
  const running =
    status === RemoteWorkerSessionStatus.RUNNING || (status === RemoteWorkerSessionStatus.IDLE && !!pendingPrompt);
  // Either side ends the session from here; the guest's header is the smaller row.
  // A guest still waiting for approval is not connected yet: offer to cancel the request.
  const awaitingApproval = !isHost && status === RemoteWorkerSessionStatus.PENDING;
  const disconnectButton = (small: boolean) =>
    !terminal &&
    !observing &&
    (awaitingApproval ? (
      <Button
        size="sm"
        className={`bg-blue-600 text-white hover:bg-blue-500 ${small ? 'h-6 px-2 text-[11px]' : ''}`}
        onClick={() => void runAction('disconnect', () => session.disconnect())}
        disabled={!!busy}
        data-testid="live-session-cancel-request"
      >
        <Trans>Cancel request</Trans>
      </Button>
    ) : (
      <Button
        size="sm"
        variant="destructive"
        className={small ? 'h-6 px-2 text-[11px]' : undefined}
        onClick={() => void runAction('disconnect', () => session.disconnect())}
        disabled={!!busy}
        data-testid="live-session-disconnect"
      >
        <PlugZap className={small ? 'me-1 h-3.5 w-3.5' : 'me-1.5 h-4 w-4'} />
        <Trans>Disconnect</Trans>
      </Button>
    ));
  const latestMessageId = messages[messages.length - 1]?.id;
  const sessionOnLatestMessage = conversationId && latestMessageId && (
    <SessionOnLatestMessage conversationId={conversationId} messageId={latestMessageId} />
  );
  const hostName = session.host_name ?? 'the host';
  const guestName = session.guest_name ?? session.guest_user_id ?? 'the guest';

  // Local vs remote, from where this machine sits: the guest's prompts are local
  // to the guest and run remotely, on the host's Claude Code; the host sees both flipped.
  const otherName = isHost ? guestName : hostName;
  // Either side may type a prompt: label each by who actually wrote it.
  const mine = (fm: FlowMessage) => authoredBy(senderOf(fm), [cloudUser?.id, localUser?.id]);
  const replyAuthor = isHost ? t`your Claude Code` : t`${hostName}'s Claude Code`;
  // Who answered a command (the machine) and a script (Flowpad), not a worker.
  const machineName = isHost ? t`your machine` : t`${hostName}'s machine`;
  const flowpadName = isHost ? t`your Flowpad` : t`${hostName}'s Flowpad`;
  const title = firstPrompt ? sessionTitle(promptTextOf(firstPrompt)) : t`Live session with ${otherName}`;

  const onSent = () => void refetch?.();

  const replyPolicyControl = (
    <Select
      value={session.effectiveReplyPolicy}
      onValueChange={(v) => void runAction('policy', () => session.setReplyPolicy(v as SessionReplyPolicy))}
      disabled={terminal || !!busy}
    >
      <SelectTrigger className="h-6 w-auto gap-1 px-2 text-[11px]" data-testid="live-session-reply-policy">
        <span className="text-muted-foreground">
          <Trans>Replies:</Trans>
        </span>
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectItem value={SessionReplyPolicy.AUTO}>
          <Trans>Auto-send</Trans>
        </SelectItem>
        <SelectItem value={SessionReplyPolicy.REVIEW}>
          <Trans>{hostName} reviews</Trans>
        </SelectItem>
      </SelectContent>
    </Select>
  );

  return (
    <FileDropZone className="flex h-full flex-col" data-testid="live-session-view">
      {approvePicker}
      <div className="flex flex-shrink-0 items-center gap-2 border-b px-4 py-1.5">
        {conversationId && (
          <button
            type="button"
            onClick={() =>
              dockNavigation.openDock(
                DockPointer.forConversation(conversationId, { messageId: session.starting_message_id ?? null }),
              )
            }
            data-testid="live-session-back"
            title={t`Back to the conversation message that started this session`}
            className="inline-flex flex-shrink-0 items-center gap-1 rounded px-1.5 py-0.5 text-xs text-muted-foreground transition-colors hover:bg-muted hover:text-foreground"
          >
            <ArrowLeft className="h-3.5 w-3.5" aria-hidden />
            <Trans>Back</Trans>
          </button>
        )}
        <span className="min-w-0 flex-1 truncate text-sm font-medium" data-testid="live-session-title" title={title}>
          {title}
        </span>
        <SessionRoleBadge role={role} />
        {isHost && session.host_process_id && <OpenSessionChatButton processId={session.host_process_id} />}
        {!observing && replyPolicyControl}
      </div>
      {/* ── pinned header ─────────────────────────────────────────────── */}
      {isHost ? (
        <div className="sticky top-0 z-10 flex flex-shrink-0 flex-wrap items-center justify-between gap-3 border-b border-amber-500/40 bg-amber-500/10 px-4 py-2">
          <div className="flex items-center gap-2 text-sm text-amber-700 dark:text-amber-300">
            <Radio className="h-4 w-4 flex-shrink-0" />
            <span>
              {status === RemoteWorkerSessionStatus.PENDING ? (
                asked.length > 1 ? (
                  <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
                    <Trans>{guestName} wants to run on your machine:</Trans>
                    <TurnKindTicks
                      asked={asked}
                      ticked={ticked}
                      onChange={(next) => setUnticked(asked.filter((k) => !next.includes(k)))}
                      disabled={!!busy}
                    />
                  </span>
                ) : (
                  <Trans>{guestName} wants to run prompts on your machine.</Trans>
                )
              ) : status === RemoteWorkerSessionStatus.IDLE ? (
                // Connected and between turns: "idle" read as "nothing is happening".
                <Trans>Live session with {guestName} on your machine · waiting for instructions</Trans>
              ) : (
                <Trans>
                  Live session with {guestName} on your machine · {statusLabel}
                </Trans>
              )}
            </span>
          </div>
          <div className="flex items-center gap-2">
            {status === RemoteWorkerSessionStatus.PENDING && (
              <>
                <Button
                  size="sm"
                  className="bg-blue-600 text-white hover:bg-blue-500"
                  onClick={() => void runAction('approve', () => approve(session, { turnKinds: ticked }))}
                  disabled={!!busy}
                  title={t`Approve this live session only`}
                  data-testid="live-session-approve"
                >
                  <CircleCheck className="me-1.5 h-4 w-4" />
                  <Trans>Approve</Trans>
                </Button>
                <Button
                  size="sm"
                  variant="outline"
                  onClick={() => void runAction('decline', () => session.decline())}
                  disabled={!!busy}
                  data-testid="live-session-decline"
                >
                  <CircleX className="me-1.5 h-4 w-4" />
                  <Trans>Decline</Trans>
                </Button>
              </>
            )}
            {sessionOnLatestMessage}
            {disconnectButton(false)}
          </div>
        </div>
      ) : (
        <div className="sticky top-0 z-10 flex flex-shrink-0 items-center gap-2 border-b bg-background px-4 py-2 text-xs text-muted-foreground">
          <Radio className={`h-3.5 w-3.5 flex-shrink-0 ${running ? 'animate-pulse text-emerald-500' : ''}`} />
          <span data-testid="live-session-status-line">
            {statusLine(running ? RemoteWorkerSessionStatus.RUNNING : status, hostName, approvedKindsLine)}
          </span>
          <div className="ms-auto flex items-center gap-2">
            {sessionOnLatestMessage}
            {disconnectButton(true)}
          </div>
        </div>
      )}

      {/* ── terminal-style exchange, latest-first; the composer below rides its context ── */}
      <LatestScroll
        className="bg-zinc-950/[.03] px-4 py-3 font-mono text-[12.5px] leading-relaxed dark:bg-zinc-50/[.03]"
        after={
          /* ── composer (guest drives; host may also type) ── */
          observing && !terminal ? null : (
            <div className="flex-shrink-0 border-t px-3 py-2">
              {terminal ? (
                <p className="text-center text-[11px] italic text-muted-foreground/70">
                  {status === RemoteWorkerSessionStatus.DECLINED ? (
                    <Trans>This live session was declined.</Trans>
                  ) : (
                    <Trans>This live session has ended.</Trans>
                  )}
                </p>
              ) : conversationId ? (
                <div className="flex flex-col gap-1">
                  <p className="text-[11px] text-muted-foreground" data-testid="live-session-input-caption">
                    {isHost ? (
                      <Trans>Runs on your machine, in your Claude Code · Enter to send</Trans>
                    ) : (
                      <Trans>Runs on {hostName}'s machine, in their Claude Code · Enter to send</Trans>
                    )}
                  </p>
                  <MessageComposer
                    key={sessionId}
                    conversationId={conversationId}
                    liveSessionId={sessionId}
                    onSent={onSent}
                    variant="terminal"
                    turnKinds={approvedKinds}
                    autoFocus
                    placeholder={
                      isHost ? t`Prompt for your Claude Code…` : t`Prompt for Claude Code on ${hostName}'s machine…`
                    }
                  />
                </div>
              ) : (
                <p className="text-center text-[11px] italic text-muted-foreground/70">
                  <Trans>This session has no bound conversation.</Trans>
                </p>
              )}
            </div>
          )
        }
      >
        {messages.length === 0 ? (
          <p className="text-muted-foreground/70" data-testid="live-session-empty">
            {isHost ? (
              <Trans>No prompts yet — {guestName}'s prompts will run here, in your Claude Code.</Trans>
            ) : observing ? (
              <Trans>No prompts yet.</Trans>
            ) : (
              <Trans>No prompts yet — type one below; it runs in Claude Code on {hostName}'s machine.</Trans>
            )}
          </p>
        ) : (
          <div className="flex flex-col gap-2">
            {messages.map((fm) => {
              if (fm.kind === FlowMessageKind.SESSION_EVENT) {
                const retry =
                  role === 'guest' && failed && conversationId && fm === failed.line
                    ? () => void runAction('retry', () => retryFailedPrompt(conversationId, sessionId, failed.text))
                    : undefined;
                return (
                  <SessionEventLine key={fm.id} text={fm.text ?? ''} onRetry={retry} retrying={busy === 'retry'} />
                );
              }
              const turn = turnOf(fm);
              const result = resultTextOf(fm);
              if (result !== null) {
                if (fm.is_draft && isHost) {
                  // Review policy: the reply waits as the host's draft — send
                  // or discard it here, in the session, never in the thread.
                  return (
                    <div key={fm.id} className="flex flex-col gap-1" data-testid="live-session-review-draft">
                      <span className="text-[11px] italic text-muted-foreground">
                        <Trans>Reply awaiting your review</Trans>
                      </span>
                      <MessageComposer draft={fm} onSent={onSent} onAfterDiscard={onSent} />
                    </div>
                  );
                }
                return (
                  <div
                    key={fm.id}
                    data-testid="live-session-reply"
                    data-turn-kind={turn.kind}
                    data-side={isHost ? 'local' : 'remote'}
                    className="flex flex-col gap-0.5 border-s-2 border-sky-500/60 ps-3"
                  >
                    <span className="select-none font-sans text-[10.5px] font-medium uppercase tracking-wide text-sky-700 dark:text-sky-300">
                      {turn.kind === 'command' ? machineName : turn.kind === 'control' ? flowpadName : replyAuthor}
                      <span className="ms-1.5 normal-case tracking-normal text-muted-foreground">
                        {turn.kind === 'command' ? (
                          <Trans>· command · exit {turn.exitCode ?? '?'}</Trans>
                        ) : turn.kind === 'control' ? (
                          turn.exitCode ? (
                            <Trans>· script · threw</Trans>
                          ) : (
                            <Trans>· script · returned</Trans>
                          )
                        ) : isHost ? (
                          <Trans>· local</Trans>
                        ) : (
                          <Trans>· remote</Trans>
                        )}
                      </span>
                    </span>
                    <div className="break-words text-foreground/90" data-testid="live-session-reply-body">
                      {turn.kind === 'prompt' ? (
                        <MarkdownView value={result} dense codeChrome={false} />
                      ) : (
                        // A command's output and a script's value are text as they came, never markdown.
                        <pre className="whitespace-pre-wrap">{result}</pre>
                      )}
                    </div>
                  </div>
                );
              }
              const prompt = promptTextOf(fm);
              if (!prompt) return null;
              return (
                <div
                  key={fm.id}
                  className="flex gap-2"
                  data-testid="live-session-prompt"
                  data-turn-kind={turn.kind}
                  data-side={mine(fm) ? 'local' : 'remote'}
                >
                  <span className="shrink-0 select-none text-emerald-600 dark:text-emerald-400">
                    {mine(fm) ? t`You` : otherName} {TURN_GLYPH[turn.kind] ?? TURN_GLYPH.prompt}
                  </span>
                  <pre className="whitespace-pre-wrap">{prompt}</pre>
                </div>
              );
            })}
          </div>
        )}
        {isHost && <LiveSessionActivity session={session} />}
      </LatestScroll>
    </FileDropZone>
  );
}
