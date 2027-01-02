import { useMemo, useRef, useState, type MouseEvent, type ReactNode } from 'react';
import { Check, CheckCheck, Clock, FileText, Forward, Loader2, type LucideIcon, Reply, Zap } from 'lucide-react';
import type { AutomationState } from '@src/hooks/conversation/useMessageAutomationSessions';
import { resendConversation, type AgenticProcess, type FlowMessage } from '@sdk';
import type { ConversationMessage } from '@sdk/entities/conversation';
import type { DeliveryStatus } from '@sdk/entities/flow-message';
import { Task, type ITask } from '@sdk/entities/task';
import { TaskChips, type TaskPeople } from './task-it';
import { MessageActionsMenu, type MessageMenuExtra } from './MessageActionsMenu';
import { OpenSessionButton, QuickWorkerButton } from '@src/components/workers/ContextWorkerToolbar';
import { FavoriteStar } from '@src/components/favorites/FavoriteStar';
import { CHIP_LAYOUT } from './EntityChip';
import { messageFavoriteRef } from '@src/components/favorites/favorite-target';
import { MarkdownView } from '@src/components/markdown-view';
import { highlightMentions } from './mentions';
import { useLinks } from '@src/components/links/LinkMenu';
import { labelLinks, withHardBreaks } from './message-markdown';
import type { LinkHandlers } from '@src/components/links/link-events';
import { AttachmentActionsRow, PromptAttachmentPreview, useAttachmentActions } from './attachment-actions';
import { useLocalUser } from './useLocalUser';
import { messageDirection } from './message-direction';
import { avatarColorForMessage } from './avatar-color';
import { formatTimeAgo } from '@src/utils/format-time-ago';
import { useLocaleInfo } from '@src/contexts/locale-context';
import { directionOfText } from '@src/lib/text-direction';
import { cn } from '@src/lib/utils';
import { ConfirmDialog } from '@src/components/ui/confirm-dialog';
import { Trans, useLingui } from '@lingui/react/macro';
import { MessageMarkChip, QuotedMessage, ReactionChips } from './ChannelMessageExtras';
import type { IMessageReaction } from '@sdk/entities/flow-message';
import type { WorkerType } from './conversation-session-constants';
import { personName } from '@src/components/conversation/participant-display';
import { MessageTags } from '@src/components/tags/MessageTags';
import { VibeButtonFace, useVibeTask } from '@src/components/vibe-button/VibeButton';
import type { VibeTask } from '@src/components/vibe-button/open-vibe-task';
import { AutomateSessionChip } from './AutomateMessage';
import { isBeingHandled } from './AgentWorkLines';

interface MessageBubbleProps {
  message: ConversationMessage;
  flowMessageId?: string;
  flowMessage?: FlowMessage | null;
  /** The conversation's process: a link's right-click offers Vibe in it, as a terminal's does. */
  run?: AgenticProcess | null;
  task?: ITask;
  senderName: string;
  /** Drawn in place of the name, when it takes more than text to say who wrote it. */
  sender?: ReactNode;
  /** Flowpad wrote the message by itself, not a person: its avatar is `Icon`, and the sender line says "Automatic"
   *  and, when known, whose computer it ran on (`from`). */
  automatic?: {
    Icon: LucideIcon;
    from?: string | null;
    /** The sender's name is Flowpad's own, so nothing has to say that it is automatic. */
    flowpad?: boolean;
  } | null;
  /** When set, the sender's name and avatar open the sender — an agent's profile. */
  onSenderClick?: () => void;
  onEditName?: (newName: string) => void;
  /** When set, the ⋮ menu offers Delete. The parent decides who may delete
   *  (sender or conversation owner) and only passes this for messages the
   *  local user is allowed to remove. Choosing it opens a destructive confirm
   *  dialog; on confirm this fires. */
  onDeleteMessage?: () => void;
  /** The delete only drops Flowpad's copy: the message stays on the channel it was sent on. */
  deleteLocalCopyOnly?: boolean;
  /** When set, the ⋮ menu offers Forward. Choosing it opens the parent's
   *  share dialog to pick the target conversation; the backend then clones the
   *  message (cloned_from_id provenance) into it. */
  onForwardMessage?: () => void;
  /** Start a worker pinned to this message (⋮ menu, the header's launch bar). */
  onLaunchWorker?: (worker: WorkerType) => void;
  /** Set when the message's body is its own surface (an app message): the tag cell and the Reply / Forward row
   *  are not drawn, and what they offered is here, first in ⋮. */
  extraItems?: MessageMenuExtra[];
  /** The session started from this message, if any: an Open button with its name on the header row. */
  messageSession?: { name: string; onOpen: () => void; onDetach?: () => void } | null;
  /** "Task it": make this message a task (a ⋮ menu item) — or, once it is one (`task`), open it
   *  from the chips under the body, which also show its status and owner. */
  taskIt?: { onClick: () => void; task?: Task | null; people?: TaskPeople };
  /** "Automate messages like this": what the Vibe button beside the tags and the ⋮ item open. */
  automate?: VibeTask;
  /** The session building an automation from this message. */
  automateSession?: AgenticProcess | null;
  /** The session an automation started on this message: ⚡ + who, a link to it. */
  automation?: {
    name: string;
    state: AutomationState;
    onOpen: () => void;
    /** The value the session handed back (its declared output): a chip that opens it in its kind's viewer. */
    value?: { label: string; onOpen: () => void } | null;
  };
  /** Spawn a Claude Code session pre-loaded with the receiver-context prompt
   *  (spec + transcript + conversation + attachments). Renders an emerald CTA
   *  chip styled like the primary attachment action when the bubble's message
   *  carries a Spec TypeId and the local user is the recipient. */
  onImplementPlan?: () => void;
  /** When a plan-implementation session already exists for this conversation,
   *  the bubble shows an "Open Plan Implementation Session" link in place of
   *  the Implement Plan chip. Set on every spec-bearing bubble in the thread
   *  once one session is live so all bubbles point at the same session. */
  onOpenPlanSession?: () => void;
  /** Open the spec's markdown in an editable Milkdown view. Fires with the
   *  Spec id the bubble carries — the bubble itself does the lookup so the
   *  parent doesn't have to thread per-message TypeIds. Independent of the
   *  Implement Plan / Open Session state — View Plan always renders when the
   *  bubble has a spec and the local user is the recipient. */
  onViewPlan?: (specId: string) => void;
  /** Whether the conversation already has a worker session — flips the Execute
   *  chip from "Run" to "<Host>'s session · new run". */
  /** Optional content rendered below the message body (e.g. attachment chips). */
  footer?: ReactNode;
  /** Visual selection — drives the Context tab. */
  isSelected?: boolean;
  /** Click on the bubble fires this so the parent can mark it selected. */
  onSelect?: () => void;
  /** The message this one quotes, drawn above the body; clicking it jumps there. */
  quoted?: { sender: string; text: string; onJump?: () => void } | null;
  /** Who reacted with what (a channel message). */
  reactions?: IMessageReaction[];
  /** When set, the ⋮ menu offers React — the channel shows reactions (`ChannelSpec.reacts`). */
  onReact?: (emoji: string, remove: boolean) => void;
  /** When set, the ⋮ menu offers Reply — the composer answers this message. */
  onReply?: () => void;
  /** The channel's replies only thread (`ChannelSpec.quotes` false): Reply says "Reply in thread". */
  replyInThread?: boolean;
  /** Same sender as the message just above, moments later: no avatar or name; time and actions on hover. */
  continuation?: boolean;
  /** The message tags the person reading it: a tinted edge, so it stands out in a long conversation. */
  mentionsViewer?: boolean;
  /** The names of the people the message tags: their `@Name` reads in bold where the body is drawn (never in the
   *  text itself, which the favorite title and copy use). */
  mentionedNames?: string[];
  /** The conversation's last message keeps Reply / Forward under it; an earlier one (`false`) shows them at the
   *  row's end on hover or when selected, and draws a line under itself. */
  latest?: boolean;
  /** Show Reply / Forward on hover even on the last message (a help request: its task bar holds the next step). */
  hoverOnly?: boolean;
}

/**
 * Three-state delivery receipt indicator (WhatsApp-style):
 *   created   → ✓        single check, muted
 *   delivered → ✓✓       double check, muted
 *   received  → ✓✓ blue  double check, accent color
 *
 * Renders nothing for incoming messages.
 */
/** A message of mine the hub does not have yet, and why — with the person's Retry when waiting
 *  will not fix it. Tinted row + border, never red text (the reason sits in the tooltip). */
function NotDelivered({ message }: { message: FlowMessage }) {
  const { t } = useLingui();
  const [retrying, setRetrying] = useState(false);
  const failure = message.delivery_failure!;
  const label =
    failure.kind === 'signed_out'
      ? t`Waiting for sign-in`
      : failure.kind === 'offline' || failure.kind === 'server_error'
        ? t`Not sent yet`
        : t`Not sent`;
  const retry = async () => {
    if (!message.conversation_id) return;
    setRetrying(true);
    try {
      await resendConversation(message.conversation_id);
    } finally {
      setRetrying(false);
    }
  };
  return (
    <span
      title={failure.message}
      className="inline-flex items-center gap-1 rounded border border-destructive/60 bg-destructive/10 px-1.5 text-[10px] text-foreground"
      data-testid="message-not-delivered"
    >
      {label}
      {failure.kind !== 'signed_out' && (
        <button
          type="button"
          onClick={() => void retry()}
          disabled={retrying}
          className="underline disabled:opacity-60"
          data-testid="message-retry-delivery"
        >
          {retrying ? t`Retrying…` : t`Retry`}
        </button>
      )}
    </span>
  );
}

/** Somebody's automation works on an answer. An agent that says how it is doing has its own line under the feed
 *  (`AgentWorkLines`). */
const isWorking = (message?: FlowMessage) => !message?.handling_state && isBeingHandled(message);

function DeliveryReceipt({ status, message }: { status: DeliveryStatus | undefined; message?: FlowMessage }) {
  const { t } = useLingui();
  const raw: string | undefined = status;
  const owed = raw === 'created' || raw === 'pending_send' || (message?.body_status as string | undefined) === 'failed';
  if (message?.outbound && message.delivery_failure && owed) return <NotDelivered message={message} />;
  if (isWorking(message)) {
    return (
      <span
        title={t`Working…`}
        className="inline-flex items-center gap-1 text-[10px] text-sky-500"
        data-testid="message-working"
      >
        <Loader2 className="h-3 w-3 animate-spin" />
        <Trans>working…</Trans>
      </span>
    );
  }
  if (!status) return null;
  if (status === 'created' || status === 'pending_send') {
    // `created` = written to the local store, NOT yet accepted by the hub.
    // Show a clock ("Pending"), not a ✓ — a single check here would give false
    // confidence the recipient got it when the outbound hub push may have failed.
    return (
      <span title={t`Pending`} className="inline-flex items-center text-muted-foreground/70">
        <Clock className="h-3 w-3" strokeWidth={2.5} />
      </span>
    );
  }
  if (status === 'sent') {
    // `sent` = accepted/stored on the hub (one check). Not yet pulled by the recipient.
    return (
      <span title={t`Sent`} className="inline-flex items-center text-muted-foreground/70">
        <Check className="h-3 w-3" strokeWidth={2.5} />
      </span>
    );
  }
  if (status === 'delivered') {
    return (
      <span title={t`Delivered`} className="inline-flex items-center text-muted-foreground/70">
        <CheckCheck className="h-3 w-3" strokeWidth={2.5} />
      </span>
    );
  }
  if (status === 'received') {
    return (
      <span title={t`Read`} className="inline-flex items-center text-sky-500">
        <CheckCheck className="h-3 w-3" strokeWidth={2.5} />
      </span>
    );
  }
  return null;
}

function formatTime(timestamp: string | undefined): string {
  if (!timestamp) return '';
  const d = new Date(timestamp);
  if (Number.isNaN(d.getTime())) return '';
  return d.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit' });
}

/**
 * Session replies are wrapped as ``Prompt response: "<reply>"`` by the
 * backend turn engine so the bubble can render the quoted middle in
 * ``<em>``. Once the user edits the draft and breaks the pattern, this returns
 * ``null`` and the message falls through to plain rendering — the italic styling
 * only applies until the user has made the message their own.
 */
const AGENT_QUOTE_PREFIX = 'Prompt response: "';
const AGENT_QUOTE_SUFFIX = '"';

function parseClaudeQuote(content: string): { prefix: string; quoted: string } | null {
  if (!content.startsWith(AGENT_QUOTE_PREFIX) || !content.endsWith(AGENT_QUOTE_SUFFIX)) return null;
  if (content.length <= AGENT_QUOTE_PREFIX.length + AGENT_QUOTE_SUFFIX.length) return null;
  const inner = content.slice(AGENT_QUOTE_PREFIX.length, -AGENT_QUOTE_SUFFIX.length);
  const unescaped = inner.replace(/\\"/g, '"').replace(/\\\\/g, '\\');
  return { prefix: 'Prompt response:', quoted: unescaped };
}

/** A body that is a whole HTML document (an email delivered as HTML). */
const HTML_DOC = /^\s*(<!doctype html|<html[\s>])/i;

/**
 * Renders an HTML email as the page it is, in a sandbox: no scripts run, links
 * open in a new window, and the frame grows to the document's own height.
 */
function HtmlMessageBody({ html }: { html: string }) {
  const [height, setHeight] = useState(200);
  const doc = useMemo(() => html.replace(/<head([^>]*)>/i, '<head$1><base target="_blank">'), [html]);
  return (
    <iframe
      title="Message"
      srcDoc={doc}
      sandbox="allow-same-origin allow-popups allow-popups-to-escape-sandbox"
      className="w-full rounded border-0 bg-white"
      style={{ height }}
      onLoad={(e) => {
        const body = e.currentTarget.contentDocument?.documentElement;
        if (body) setHeight(body.scrollHeight);
      }}
    />
  );
}

const NO_NAMES: string[] = [];

/** The message body text. Only plain text needs `whitespace-pre-wrap` to keep its newlines; the rest is markdown or HTML. */
function MessageBody({
  content,
  isBot,
  isNote,
  links,
  mentionedNames,
}: {
  content: string;
  isBot: boolean;
  /** A private message: its text is in the colour of the NOTE: box around it (`PrivateMessageFrame`). */
  isNote: boolean;
  links: LinkHandlers | null;
  mentionedNames: string[];
}) {
  const tone = isNote ? 'text-amber-900 dark:text-amber-100' : isBot ? 'text-foreground/70' : 'text-foreground/90';
  const bodyClass = cn('break-words text-sm', isBot && 'italic', tone);
  const claudeQuote = parseClaudeQuote(content);
  if (claudeQuote) {
    // The executed reply renders as real Markdown (bold, lists, code fences,
    // tables) via the canonical MarkdownView so it reads "pretty" — not a flat
    // italic quote. The muted "Prompt response:" label still flags it as an
    // unedited draft.
    return (
      <div className={cn('text-sm', tone)}>
        <span className="font-medium text-muted-foreground">{claudeQuote.prefix}</span>
        <div className={cn('mt-1 break-words', !isNote && 'text-foreground/85')}>
          <MarkdownView value={claudeQuote.quoted} compact links={links} />
        </div>
      </div>
    );
  }
  if (HTML_DOC.test(content)) return <HtmlMessageBody html={content} />;
  // Without a message to resolve against, a link could only fail — keep it text.
  if (!links) return <div className={cn('whitespace-pre-wrap', bodyClass)}>{content}</div>;
  return (
    <div className={bodyClass}>
      <MarkdownView
        value={withHardBreaks(labelLinks(highlightMentions(content, mentionedNames)))}
        compact
        dense
        links={links}
      />
    </div>
  );
}

/** Reply / Forward: labeled buttons under the message body. */
const LABELED_ACTION_CLASS =
  'inline-flex items-center gap-1.5 rounded-md border border-input bg-background px-2.5 py-1 text-xs font-medium text-foreground hover:bg-accent';

export function MessageBubble({
  message,
  flowMessageId,
  flowMessage,
  run,
  senderName,
  sender,
  automatic = null,
  onSenderClick,
  onEditName,
  onDeleteMessage,
  deleteLocalCopyOnly = false,
  onForwardMessage,
  onLaunchWorker,
  extraItems,
  messageSession,
  taskIt,
  automate,
  automateSession,
  automation,
  onImplementPlan,
  onOpenPlanSession,
  onViewPlan,
  footer,
  isSelected,
  onSelect,
  quoted,
  reactions,
  onReact,
  onReply,
  replyInThread,
  continuation = false,
  mentionsViewer = false,
  mentionedNames = NO_NAMES,
  latest = true,
  hoverOnly = false,
}: MessageBubbleProps) {
  const { t } = useLingui();
  const vibe = useVibeTask(automate);
  const [editing, setEditing] = useState(false);
  const [editValue, setEditValue] = useState('');
  const [confirmingDelete, setConfirmingDelete] = useState(false);
  const { localUser } = useLocalUser();
  // Links in the body resolve against this message, exactly as a terminal's resolve against its shell.
  const linkSource = useRef(flowMessage ?? null);
  const conversationId = flowMessage?.conversation_id;
  const favoriteRef = useMemo(
    () => (flowMessageId && conversationId ? messageFavoriteRef(flowMessageId, conversationId, message.content) : null),
    [flowMessageId, conversationId, message.content],
  );
  linkSource.current = flowMessage ?? null;
  const direction = messageDirection(flowMessage, localUser?.id);
  const isFromOther = direction === 'received';
  // A command someone else wrote never runs on a click: it opens the menu.
  const links = useLinks(linkSource, run, { trusted: !isFromOther });
  const isOutgoing = direction === 'sent';
  const showReceipt = isOutgoing && !flowMessage?.is_draft;

  // Attachment-action pairs: every CTA (View/Implement Plan, …) comes from
  // the registry — the bubble only assembles the context. The prompt PREVIEW
  // renders for ANY message carrying a prompt attachment (sender sees what
  // the receiver sees); a prompt carries no registry CTA — consent lives on
  // the session card under the opening message (and, while a request waits for the
  // viewer, in the preview itself: `PromptRequestAnswerContext`). `hasPlanSession === !!onOpenPlanSession` (set on
  // every spec-bearing bubble once one session is live in the thread).
  const { actions, promptAttachments, promptEntityTypeId } = useAttachmentActions({
    fm: flowMessage,
    messageId: flowMessageId,
    isFromOther,
    hasPlanSession: !!onOpenPlanSession,
    handlers: {
      implementPlan: onImplementPlan,
      openPlanSession: onOpenPlanSession,
      viewPlan: onViewPlan,
    },
  });
  const showPromptRow = promptAttachments.length > 0 || actions.length > 0;

  const startEdit = () => {
    setEditValue(senderName);
    setEditing(true);
    onSelect?.();
  };

  const commitEdit = () => {
    setEditing(false);
    const trimmed = editValue.trim();
    if (trimmed && trimmed !== senderName && onEditName) {
      onEditName(trimmed);
    }
  };

  const localeDir = useLocaleInfo().dir;
  const isBot = message.role === 'bot';
  const displayName = isBot ? t`Claude` : personName({ name: senderName });
  const initial = (displayName.trim()[0] ?? '?').toUpperCase();
  const time = formatTime(message.timestamp);
  const ago = formatTimeAgo(message.timestamp);

  // The sender (avatar + name) is ONE element kind: a button when there is somewhere to open, else plain.
  const SenderTag = onSenderClick ? 'button' : 'span';
  const senderProps = onSenderClick ? { type: 'button' as const, onClick: onSenderClick } : {};

  const handleBubbleClick = (e: MouseEvent<HTMLDivElement>) => {
    if (!onSelect) return;
    // A click inside a portaled menu still bubbles here through React; only the bubble's own DOM selects.
    if (!e.currentTarget.contains(e.target as Node)) return;
    // Ignore clicks that originated on interactive children (buttons, links,
    // inputs) so name-edit / attachment actions / attachment downloads keep
    // their native behaviour without double-firing selection.
    const target = e.target as HTMLElement;
    if (target.closest('button, a, input, textarea, [role="menu"], [data-link]')) return;
    onSelect();
  };

  const showActions = !editing && !extraItems;
  const canLaunch = !messageSession && flowMessageId && onLaunchWorker;
  const actionButtons =
    showActions && (onReply || onForwardMessage || canLaunch) ? (
      <>
        {onReply && (
          <button type="button" onClick={onReply} className={LABELED_ACTION_CLASS} data-testid="message-reply">
            <Reply className="size-3.5" />
            {replyInThread ? t`Reply in thread` : t`Reply`}
          </button>
        )}
        {onForwardMessage && (
          <button
            type="button"
            onClick={onForwardMessage}
            className={LABELED_ACTION_CLASS}
            data-testid="message-forward"
          >
            <Forward className="size-3.5 rtl:-scale-x-100" />
            {t`Forward`}
          </button>
        )}
        {canLaunch && (
          <QuickWorkerButton
            onLaunch={canLaunch}
            variant="forward"
            className={LABELED_ACTION_CLASS}
            testId={`message-quick-worker-${flowMessageId}`}
          />
        )}
      </>
    ) : null;
  // An earlier message: the same buttons at the row's end, shown on hover, on focus, or once it is selected (a tap).
  const below = latest && !hoverOnly;
  const belowActions = below ? actionButtons : null;
  const reveal = !below && actionButtons && isSelected ? 'opacity-100' : 'opacity-0';
  // A follow-up message's header floats over its first line, at the side that line ends on: the text's own
  // direction decides it, as in MarkdownView, not the interface's, or it would cover the first words.
  const firstBlock = message.content.trim().split(/\n\s*\n/, 1)[0];
  const lineEnd = directionOfText(firstBlock, localeDir) === 'ltr' ? 'right-1' : 'left-1';
  const hoverActions =
    !below && actionButtons ? (
      <span
        className={`flex items-center gap-1.5 self-center ${
          continuation ? '' : `ms-auto transition-opacity focus-within:opacity-100 group-hover:opacity-100 ${reveal}`
        }`}
        data-testid="message-hover-actions"
      >
        {actionButtons}
      </span>
    ) : null;

  return (
    <div
      className={`group relative flex gap-2 rounded p-1 transition-colors ${continuation ? '-mt-3 pt-0' : ''} ${
        onSelect ? 'cursor-pointer' : ''
      } ${isSelected ? 'bg-muted/30 ring-1 ring-ring/40 max-md:animate-[target-tint_2.4s_ease-out]' : ''} ${
        mentionsViewer ? 'border-s-2 border-primary bg-primary/5' : ''
      }`}
      onClick={handleBubbleClick}
      data-mentions-viewer={mentionsViewer || undefined}
      data-testid={flowMessageId ? `message-bubble-${flowMessageId}` : undefined}
    >
      <SenderTag
        {...senderProps}
        aria-hidden={continuation || undefined}
        tabIndex={continuation ? -1 : undefined}
        aria-label={onSenderClick && !continuation ? t`Open ${displayName}` : undefined}
        className={`${continuation ? 'invisible h-0' : 'h-8'} flex w-8 shrink-0 items-center justify-center rounded-full text-xs font-semibold ${
          automatic?.flowpad
            ? 'border border-violet-500/40 bg-violet-500/10 text-violet-700 dark:text-violet-300'
            : automatic
              ? 'bg-muted text-foreground'
              : `text-white ${avatarColorForMessage(message.role, message.sender_id)}`
        }`}
      >
        {automatic ? <automatic.Icon className="h-3.5 w-3.5" /> : initial}
      </SenderTag>
      <div className="flex min-w-0 flex-1 flex-col">
        <div
          className={
            continuation
              ? `absolute ${lineEnd} top-0 z-10 flex items-baseline gap-2 rounded bg-background px-1 transition-opacity focus-within:opacity-100 group-hover:opacity-100 ${reveal}`
              : 'flex items-baseline gap-2'
          }
        >
          {continuation && hoverActions}
          {!editing && favoriteRef && (
            <span className="self-center" data-testid={`message-favorite-star-${flowMessageId}`}>
              <FavoriteStar {...favoriteRef} size={16} hoverSurface="none" className="p-0.5" />
            </span>
          )}
          {!isBot && editing ? (
            <input
              className="border-b border-input bg-transparent text-sm font-semibold text-foreground focus:outline-none"
              value={editValue}
              onChange={(e) => setEditValue(e.target.value)}
              onBlur={commitEdit}
              onKeyDown={(e) => {
                if (e.key === 'Enter') e.currentTarget.blur();
                if (e.key === 'Escape') setEditing(false);
              }}
              autoFocus
            />
          ) : continuation ? null : (
            <SenderTag
              {...senderProps}
              className={`text-sm font-semibold text-foreground ${automatic ? 'whitespace-nowrap' : ''} ${onSenderClick ? 'hover:underline' : ''}`}
              data-testid={onSenderClick ? 'message-sender-link' : undefined}
            >
              {sender ?? displayName}
            </SenderTag>
          )}
          {automatic && !automatic.flowpad && (
            <>
              <span
                className="whitespace-nowrap rounded border px-1 text-[10px] text-muted-foreground"
                data-testid="message-automatic"
              >
                <Trans>Automatic</Trans>
              </span>
              {automatic.from && (
                <span className="whitespace-nowrap text-[10px] text-muted-foreground">
                  <Trans>from {automatic.from}’s computer</Trans>
                </span>
              )}
            </>
          )}
          {time && (
            <span className="text-[10px] text-muted-foreground">
              {time}
              {ago && <span className="ms-1 opacity-70">· {ago}</span>}
            </span>
          )}
          {showReceipt && <DeliveryReceipt status={flowMessage?.delivery_status} message={flowMessage ?? undefined} />}
          {!editing && flowMessage && !extraItems && <MessageTags message={flowMessage} />}
          {!editing && !extraItems && automate && vibe.available && (
            <VibeButtonFace
              vibe={vibe}
              title={automate.title}
              className="self-center p-0.5"
              testId="message-automate-button"
            />
          )}
          {!editing && (
            <span className="self-center">
              <MessageActionsMenu
                flowMessageId={flowMessageId}
                conversationId={flowMessage?.conversation_id ?? undefined}
                messageText={message.content}
                origin={flowMessage?.origin}
                forwarded={!!flowMessage?.cloned_from_id}
                onReact={onReact ? (emoji) => onReact(emoji, false) : undefined}
                onLaunchWorker={onLaunchWorker}
                session={messageSession}
                extraItems={extraItems}
                onTaskIt={taskIt && !taskIt.task ? taskIt.onClick : undefined}
                onAutomate={!extraItems && vibe.available ? () => vibe.open() : undefined}
                onEditName={!isBot && onEditName ? startEdit : undefined}
                onDelete={onDeleteMessage ? () => setConfirmingDelete(true) : undefined}
                deleteLocalCopyOnly={deleteLocalCopyOnly}
                blocked={
                  flowMessage?.automationBlocked
                    ? { onRunOnce: () => void flowMessage.runOnce(), onRunAlways: () => void flowMessage.runAlways() }
                    : undefined
                }
              />
            </span>
          )}
          {!continuation && hoverActions}
        </div>
        {quoted && <QuotedMessage sender={quoted.sender} text={quoted.text} onJump={quoted.onJump} />}
        {flowMessage?.mark && <MessageMarkChip mark={flowMessage.mark} />}
        {message.content && (
          <MessageBody
            content={message.content}
            isBot={isBot}
            isNote={!!flowMessage?.is_private}
            links={flowMessage ? links.handlers : null}
            mentionedNames={mentionedNames}
          />
        )}
        {links.menu}
        {showPromptRow && (
          <AttachmentActionsRow
            actions={actions}
            preview={
              promptAttachments.length > 0 ? (
                <PromptAttachmentPreview
                  attachments={promptAttachments}
                  messageId={flowMessageId}
                  promptEntityTypeId={promptEntityTypeId}
                />
              ) : undefined
            }
          />
        )}
        {footer}
        {showActions && (belowActions || messageSession) && (
          <div className="mt-1.5 flex items-center gap-1.5" data-testid="message-reply-forward">
            {belowActions}
            {messageSession && (
              // Once a session was started from this message, the button opens it, named by its short description.
              <OpenSessionButton
                onOpen={messageSession.onOpen}
                name={messageSession.name}
                title={t`Open the session started from this message`}
                detach={
                  messageSession.onDetach && {
                    onClick: messageSession.onDetach,
                    title: t`Detach this message from the session`,
                  }
                }
                testIdPrefix={`message-${flowMessageId}`}
              />
            )}
          </div>
        )}
        {automateSession && !editing && (
          <div className="mt-1.5 flex">
            <AutomateSessionChip session={automateSession} />
          </div>
        )}
        {automation && !editing && (
          <div className="mt-1.5 flex flex-wrap items-center gap-1.5" data-testid="message-automation-chips">
            <button
              type="button"
              onClick={automation.onOpen}
              className={`${CHIP_LAYOUT} border ${
                automation.state === 'failed'
                  ? 'border-dashed border-border text-muted-foreground'
                  : 'border-foreground/25 bg-background text-foreground'
              }`}
              title={t`Open the session`}
              data-testid="message-automation-chip"
              data-status={automation.state}
            >
              {automation.state === 'working' ? (
                <Loader2 className="h-3 w-3 shrink-0 animate-spin" />
              ) : (
                <Zap className="h-3 w-3 shrink-0" />
              )}
              <span className="max-w-[24rem] truncate">{automation.name}</span>
            </button>
            {automation.value && (
              <button
                type="button"
                onClick={automation.value.onOpen}
                className={`${CHIP_LAYOUT} border border-foreground/25 bg-background text-foreground hover:bg-accent`}
                title={t`Open what it returned`}
                data-testid="message-automation-value"
              >
                <FileText className="h-3 w-3 shrink-0" />
                <span className="max-w-[24rem] truncate">{automation.value.label}</span>
              </button>
            )}
          </div>
        )}
        {/* An opened task stays in view: its chip (opens it), its status and its owner — both act here. */}
        {taskIt?.task && !editing && <TaskChips task={taskIt.task} onOpen={taskIt.onClick} people={taskIt.people} />}
        {reactions && reactions.length > 0 && <ReactionChips reactions={reactions} onToggle={onReact} />}
        {!latest && <div className="mt-2 border-t border-border/60" data-testid="message-divider" />}
      </div>
      {vibe.dialog}
      {onDeleteMessage && (
        <ConfirmDialog
          open={confirmingDelete}
          onOpenChange={setConfirmingDelete}
          title={deleteLocalCopyOnly ? t`Remove this message from Flowpad?` : t`Delete this message?`}
          description={
            deleteLocalCopyOnly
              ? t`Removes Flowpad's copy. The message stays where it was sent.`
              : t`This permanently deletes the message and all of its data for everyone in the conversation. This can't be undone.`
          }
          confirmLabel={deleteLocalCopyOnly ? t`Remove` : t`Delete`}
          variant="destructive"
          onConfirm={onDeleteMessage}
        />
      )}
    </div>
  );
}
