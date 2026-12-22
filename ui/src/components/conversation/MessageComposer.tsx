import { isHubOnly } from '@src/navigation/hub-runtime';
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import {
  Boxes,
  File as FileIcon,
  Lock,
  MessagesSquare,
  MonitorPlay,
  Paperclip,
  Plus,
  Send,
  Smile,
  SquareTerminal,
  Trash2,
  X,
} from 'lucide-react';
import { dataContext, TypeId, type AssetDescriptor, type FlowMessage } from '@sdk';
import type { TaskableMessage } from '@sdk/entities/task';
import { sendReply, sendToChannel } from '@sdk/entities/notifications';
import { useCloudLoginGate } from '@src/hooks/use-cloud-login-gate';
import { notify } from '@src/notifications';
import { cn } from '@src/lib/utils';
import { errorMessage } from '@src/lib/error-message';
import { AssetManagerPopover } from '@src/components/asset-manager/AssetManagerPopover';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@src/components/ui/dropdown-menu';
import { ShareToConversationDialog } from '@src/components/share-to-conversation/ShareToConversationDialog';
import { genericEntityShareSource, type ShareSource } from '@src/hooks/share-sources';
import { displayLabelForDescriptor } from '@src/components/asset-manager/asset-row-helpers';
import { SecureSendDialog } from './SecureSendDialog';
import { MAX_FILE_SIZE_LABEL } from './constants';
import { AssetRefChips, useAssetRefSelection } from './AttachMenu';
import { mergePickedFiles } from './FileAttachmentPicker';
import { EmojiPicker } from './EmojiPicker';
import { buildSessionStartExtras, type SessionHost } from './session-start';
import { useLocalUser } from './useLocalUser';
import { TaskItIcon, taskItHint } from './task-it';
import { useScrollToLatest } from './LatestScroll';
import { SAVE_DEBOUNCE_MS, useComposerDraft } from './useComposerDraft';
import { readDraft, writeDraft } from '@src/components/entity-execution-panel/composer-drafts';
import { imageFilesFromClipboardData, isImageFile } from '@src/utils/clipboard-image';
import { annotateImageFiles } from '@src/components/image-annotator/annotate-files';
import { Trans, useLingui } from '@lingui/react/macro';
import { isMobile, submitOnEnter } from '@src/hooks/use-mobile';
import { useTextDirection } from '@src/hooks/use-text-direction';
import type { ConversationParticipant } from '@sdk/entities/conversation';
import { insertMention, mentionOptions, mentionQueryAt, mentionedIn, type MentionPick } from './mentions';

interface MessageComposerProps {
  /** Conversation to append to. Falls back to the draft's `conversation_id`. */
  conversationId?: string;
  disabled?: boolean;
  /** Overrides the reply placeholder. Used when the composer is gated, so the
   *  box explains why instead of inviting a reply that goes nowhere. */
  placeholder?: string;
  /** When set, this conversation caches a cloud thread and Send pushes the
   *  reply back into that channel instead of the hub. */
  channel?: string;
  /** Agent scope required by channel reply authorization. */
  agentId?: string;
  /** Fires when a channel send is accepted (dispatched, not delivered). */
  onChannelSent?: (text: string) => void;
  /** Live-session composer: every send is a follow-up turn stamped with this
   *  session id (the backend appends the snapshot-carrier attachment). Set by
   *  LiveSessionView; the plain conversation composer leaves it unset. */
  liveSessionId?: string;
  /** Inside a session view: the kinds of turn its host approved. With more than prompts, the
   *  input offers a switch and sends the text as the chosen kind. */
  turnKinds?: readonly string[];
  /** The participant whose machine a prompt runs on. When set (with
   *  `onStartLiveSession`), the composer offers the live-session icon. Null = plain chat box. */
  sessionHost?: SessionHost | null;
  /** The live-session icon: open the conversation's live session (starting one
   *  if none is open) — the caller navigates to it. */
  onStartLiveSession?: () => void;
  /** `terminal`: the live-session view's input — a mono prompt line (`❯`) whose
   *  sends run on the other machine. */
  variant?: 'chat' | 'terminal';
  /** Put the cursor in the box on mount (the session view waiting for a prompt). */
  autoFocus?: boolean;
  /** Fires after a successful send (fresh reply OR draft promoted to a reply). */
  onSent?: () => void;
  /**
   * Draft mode. When set, this composer edits a reply held for review (a live
   * session's draft `FlowMessage`): it auto-saves edits, renders as a "Draft"
   * bubble with a Discard action, and Send sends that same message.
   * When omitted, it's the regular bottom-of-conversation reply box.
   */
  draft?: FlowMessage | null;
  /** Draft mode only — fires after a successful discard. */
  onAfterDiscard?: () => void;
  /** A channel send can carry files (`ChannelSpec.accepts_attachments`): the paperclip is live. */
  channelAcceptsFiles?: boolean;
  /** Replaces the hub send for a conversation whose messages go somewhere else (an IT operation's conversation
   *  asks its machines again). Gets the text and files; the composer still clears and reports as after a send. */
  onSend?: ((text: string, files: File[], mentions: string[]) => Promise<void>) | null;
  /** The message the next send answers (it quotes it and joins its thread); `inThread` when the
   *  channel's replies only thread. */
  replyTo?: { id: string; sender: string; text: string; inThread?: boolean } | null;
  /** Dismiss the reply banner (and fires after a send that answered it). */
  onClearReply?: () => void;
  /**
   * Keep what is written here as the conversation's draft, so it is there when the conversation is
   * opened again: null = the conversation's own composer, a thread id = that thread's. Omitted = this
   * composer keeps no draft. Give the composer a `key` per conversation and thread — a draft belongs to
   * one composer for its whole life.
   */
  draftThread?: string | null;
  /** The stored draft answers this message: show it as the reply again. */
  onRestoreReply?: (messageId: string) => void;
  /** The thread this composer writes into (a `?thread=` view). A send with no explicit `replyTo`
   *  lands in it: `rootId` joins a native thread without quoting; `answerId` answers a channel
   *  thread's newest message, which is how an email/Slack reply finds its thread. */
  threadTarget?: { title: string; rootId?: string | null; answerId?: string | null } | null;
  /** "Task it" on send: when set, the composer offers a toggle; a send with it on hands the sent
   *  message here (the same call the bubble's Task it makes). Plain conversation sends only. */
  onTaskIt?: (sent: TaskableMessage) => void;
  /** The conversation's members: typing `@` offers them, and a send carries who was tagged. Unset (a channel
   *  conversation, a live session) = no tags. `viewerId` is the person typing -- never offered. */
  mentionable?: ConversationParticipant[] | null;
  viewerId?: string | null;
}

/** Ceiling for the auto-growing composer (~10 lines of text). Past this the
 *  textarea scrolls instead of eating the conversation above it. */
const MAX_COMPOSER_HEIGHT_PX = 240;

/** The flat icon buttons of the attach row (file, asset, emoji, live session). */
const ICON_BUTTON_CLASS =
  'flex h-11 w-11 shrink-0 items-center justify-center rounded text-muted-foreground md:h-7 md:w-7 transition-colors hover:bg-muted hover:text-foreground disabled:opacity-40';

/** Grow a textarea to what is typed in it — wrapped lines count — up to MAX_COMPOSER_HEIGHT_PX. */
function fitToContent(textarea: HTMLTextAreaElement | null) {
  if (!textarea) return;
  // Reset first, so scrollHeight reports the content and not the current, larger box.
  textarea.style.height = 'auto';
  textarea.style.height = `${Math.min(textarea.scrollHeight, MAX_COMPOSER_HEIGHT_PX)}px`;
}

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function PendingFileChip({ file, disabled, onRemove }: { file: File; disabled?: boolean; onRemove: () => void }) {
  const { t } = useLingui();
  const image = isImageFile(file);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);

  useEffect(() => {
    if (!image || typeof URL === 'undefined' || typeof URL.createObjectURL !== 'function') {
      setPreviewUrl(null);
      return;
    }
    const url = URL.createObjectURL(file);
    setPreviewUrl(url);
    return () => URL.revokeObjectURL(url);
  }, [file, image]);

  // Image rows show a thumbnail (or a fallback icon while the object URL warms
  // up); non-image rows show a small inline icon. The name/size and the remove
  // button are identical for both — only the leading visual and spacing vary.
  return (
    <li
      className={`flex items-center gap-2 rounded border border-input bg-muted/40 text-xs ${
        image ? 'p-1.5' : 'px-2 py-1'
      }`}
    >
      {image ? (
        <div className="flex h-16 w-16 shrink-0 items-center justify-center overflow-hidden rounded border border-border bg-background">
          {previewUrl ? (
            <img src={previewUrl} alt={file.name} className="h-full w-full object-contain" />
          ) : (
            <FileIcon className="h-5 w-5 text-muted-foreground" />
          )}
        </div>
      ) : (
        <FileIcon className="h-3 w-3 shrink-0 text-muted-foreground" />
      )}
      <div className={`flex min-w-0 flex-1 ${image ? 'flex-col gap-0.5' : 'items-center gap-2'}`}>
        <span className="flex-1 truncate text-foreground" title={file.name}>
          {file.name}
        </span>
        <span className="shrink-0 text-muted-foreground">{formatSize(file.size)}</span>
      </div>
      <button
        type="button"
        onClick={onRemove}
        disabled={disabled}
        title={t`Remove attachment`}
        className="shrink-0 rounded p-0.5 text-muted-foreground transition-colors hover:text-destructive disabled:pointer-events-none"
      >
        <X className="h-3 w-3" />
      </button>
    </li>
  );
}

/**
 * The single conversation composer. Two modes share one implementation
 * (attach File / Asset / Repo, the session-start toggle, and the `sendReply`
 * send path): the regular reply box, and — when `draft` is supplied — an
 * editable draft bubble. This is the one place the conversation attaches assets, so a
 * feature added here (e.g. Attach Repo) reaches every send surface.
 */
/** The message a send answers: the one the person picked, else the open thread's; null: the newest. */
export const answeredMessageId = (
  replyTo: { id?: string | null } | null,
  threadTarget: { answerId?: string | null } | null,
): string | null => replyTo?.id || threadTarget?.answerId || null;

export function MessageComposer({
  conversationId,
  disabled,
  placeholder,
  channel,
  agentId,
  onChannelSent,
  liveSessionId,
  turnKinds,
  sessionHost,
  onStartLiveSession,
  variant = 'chat',
  autoFocus = false,
  onSent,
  draft,
  onAfterDiscard,
  channelAcceptsFiles = false,
  onSend = null,
  replyTo = null,
  onClearReply,
  draftThread,
  onRestoreReply,
  threadTarget = null,
  onTaskIt,
  mentionable = null,
  viewerId = null,
}: MessageComposerProps) {
  const { t } = useLingui();
  const ensureCloudLogin = useCloudLoginGate();
  const { localUser } = useLocalUser();
  const scrollToLatest = useScrollToLatest();
  const isDraftMode = !!draft;
  const effectiveConversationId = conversationId ?? draft?.conversation_id ?? undefined;

  // A live-session prompt survives navigating away and back, like a tab session's draft.
  const draftScope = !isDraftMode && liveSessionId ? `live-session:${liveSessionId}` : undefined;
  const [text, setText] = useState(draft?.text ?? readDraft(draftScope));
  const [assetPickerOpen, setAssetPickerOpen] = useState(false);
  const [credentialPickerOpen, setCredentialPickerOpen] = useState(false);
  const [secureSendOpen, setSecureSendOpen] = useState(false);
  const [secretShareSource, setSecretShareSource] = useState<ShareSource | null>(null);
  const [files, setFiles] = useState<File[]>([]);
  const [assetRefs, setAssetRefs] = useState<AssetDescriptor[]>([]);
  // "Task it" on send: the next send also becomes a task. One send's worth — resets after it.
  const [taskItOn, setTaskItOn] = useState(false);
  // Prompt call on send: a second box takes a one-shot prompt the receiver approves and runs once.
  const [promptCallOn, setPromptCallOn] = useState(false);
  const [promptText, setPromptText] = useState('');
  const textDir = useTextDirection(text);
  const promptDir = useTextDirection(promptText);
  const promptRef = useRef<HTMLTextAreaElement | null>(null);
  const [sending, setSending] = useState(false);
  const [discarding, setDiscarding] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const textareaRef = useRef<HTMLTextAreaElement | null>(null);
  // `@name`: the people picked from the list (what the send carries, while their `@Name` stays in the text), the
  // tag being typed, and the highlighted row. Only the plain conversation box tags -- not a draft, a channel or a session.
  const canMention = !!mentionable?.length && !isDraftMode && !channel && !liveSessionId;
  const [picked, setPicked] = useState<MentionPick[]>([]);
  const [mentionAt, setMentionAt] = useState<{ start: number; query: string } | null>(null);
  const [mentionRow, setMentionRow] = useState(0);
  const mentionRows = useMemo(
    () => (canMention && mentionAt ? mentionOptions(mentionable, viewerId, mentionAt.query) : []),
    [canMention, mentionAt, mentionable, viewerId],
  );
  const watchMention = (value: string, caret: number | null) => {
    if (!canMention) return;
    setMentionAt(mentionQueryAt(value, caret ?? value.length));
    setMentionRow(0);
  };
  const pickMention = (person: MentionPick) => {
    const textarea = textareaRef.current;
    if (!mentionAt || !textarea) return;
    const next = insertMention(text, mentionAt.start, textarea.selectionStart ?? text.length, person.name);
    setText(next.text);
    setPicked((prev) => (prev.some((p) => p.id === person.id) ? prev : [...prev, person]));
    setMentionAt(null);
    requestAnimationFrame(() => {
      textarea.focus();
      textarea.selectionStart = textarea.selectionEnd = next.caret;
    });
  };

  // The session-start control lives on the plain conversation composer only:
  // inside a session view every send is already a turn of that session.
  // Why the live-session and prompt buttons are disabled (null = available); the buttons show it.
  const sessionUnavailableReason = isDraftMode
    ? t`Send the first message to start the conversation, then a live session can run`
    : !sessionHost
      ? t`No other participant's machine in this conversation to run on`
      : !onStartLiveSession
        ? t`Live sessions are not available here`
        : null;
  const canStartSession = !liveSessionId && sessionUnavailableReason === null;
  const promptBoxOpen = promptCallOn && canStartSession;
  // The prompt this send carries; an open box left empty sends a plain message.
  const callPrompt = promptBoxOpen ? promptText.trim() : '';
  const terminal = variant === 'terminal';
  // What the next turn runs as. A kind the host no longer allows falls back to a prompt.
  const [pickedKind, setPickedKind] = useState('prompt');
  const offeredKinds = liveSessionId && turnKinds && turnKinds.length > 1 ? turnKinds : null;
  const turnKind = offeredKinds?.includes(pickedKind) ? pickedKind : 'prompt';
  useEffect(() => {
    if (autoFocus) textareaRef.current?.focus();
  }, [autoFocus]);
  const isBusy = sending || discarding;
  const isDisabled = disabled || isBusy;
  // A channel carries files only when its spec says so — offering the paperclip anywhere else would
  // invite an attachment the channel refuses. Assets are Flowpad's own: never through a channel.
  const attachmentsDisabled = isDisabled || (!!channel && !channelAcceptsFiles);
  const assetsDisabled = isDisabled || !!channel;

  // Each box grows with what is typed in it, then scrolls.
  useLayoutEffect(() => {
    fitToContent(textareaRef.current);
  }, [text, isDraftMode]);
  useLayoutEffect(() => {
    fitToContent(promptRef.current);
  }, [promptText, promptBoxOpen]);

  // Draft auto-save: persist edits into the FlowMessage so a reload doesn't
  // lose them. No-op outside draft mode.
  const lastSavedRef = useRef(draft?.text ?? '');
  useEffect(() => {
    if (!draft) return;
    if (text === lastSavedRef.current) return;
    const handle = setTimeout(() => {
      if (text === lastSavedRef.current) return;
      draft.text = text;
      lastSavedRef.current = text;
      void draft.save().catch((err) => {
        console.error('[MessageComposer] draft auto-save failed', err);
      });
    }, SAVE_DEBOUNCE_MS);
    return () => clearTimeout(handle);
  }, [text, draft]);

  useEffect(() => {
    writeDraft(draftScope, text);
  }, [draftScope, text]);

  // The conversation's draft: what is held here, stored as it changes and handed back on mount.
  // Only where messages are rows of a local store — the hub page holds it in memory, as before.
  const keepsDraft =
    draftThread !== undefined && !isDraftMode && !!effectiveConversationId && dataContext.caps.localFiles;
  const threadRootId = threadTarget?.rootId ?? null;
  const draftKey = keepsDraft ? { conversationId: effectiveConversationId, threadId: draftThread, threadRootId } : null;
  const stored = useComposerDraft(
    draftKey,
    {
      text,
      files,
      assetRefs,
      replyToId: replyTo?.id ?? null,
      taskIt: taskItOn,
      promptCall: promptCallOn,
      promptText,
    },
    (saved) => {
      setText(saved.text);
      setFiles(saved.files);
      setAssetRefs(saved.assetRefs);
      setTaskItOn(saved.taskIt);
      setPromptCallOn(saved.promptCall);
      setPromptText(saved.promptText);
      if (saved.replyToId) onRestoreReply?.(saved.replyToId);
    },
  );

  // A send asked for in the same update as the text/files it sends: `send` reads
  // both from its render, so it must run in the render that already has them.
  const [sendQueued, setSendQueued] = useState(false);

  // Paste, drop and the picker all land here. Images go through the annotator
  // first (markup + caption); `initialCaption` prefills the caption with text
  // that came on the clipboard. The caption IS the message: with nothing typed
  // yet it is sent straight away with the image (WhatsApp-style); otherwise it
  // is inserted at the caret, `caret` captured before the dialog took focus.
  const addFiles = async (
    incoming: FileList | File[] | null,
    { initialCaption, caret }: { initialCaption?: string; caret?: { start: number; end: number } } = {},
  ): Promise<void> => {
    if (!incoming) return;
    // Offer markup on captured images before attaching. Size cap is applied
    // after annotation since the flattened PNG may be larger than the original.
    const { files: annotated, caption } = await annotateImageFiles(Array.from(incoming), { initialCaption });
    if (annotated.length === 0) return; // markup cancelled → do nothing
    // Size is a property of each file alone, so what gets rejected is known up front; the
    // functional update still merges into the LATEST selection (dedup against it).
    const { rejectedNames: tooBig } = mergePickedFiles([], annotated);
    setFiles((prev) => mergePickedFiles(prev, annotated).files);
    setError(
      tooBig.length === 0
        ? null
        : tooBig.length === 1
          ? t`"${tooBig[0]}" is over ${MAX_FILE_SIZE_LABEL} and was not attached.`
          : t`${tooBig.length} files over ${MAX_FILE_SIZE_LABEL} were not attached: ${tooBig.join(', ')}.`,
    );
    const nothingTyped = !(textareaRef.current?.value ?? text).trim();
    if (caption && nothingTyped && !isDraftMode && !isDisabled && tooBig.length < annotated.length) {
      setText(caption);
      setSendQueued(true);
      return;
    }
    if (caption) {
      insertAtCaret(caption, caret);
      return;
    }
    // Back to the text: the annotator dialog took focus and hands it to <body> on close, so
    // whatever attached the file — paste, drop, the picker — the next keystroke goes to the reply.
    requestAnimationFrame(() => textareaRef.current?.focus());
  };

  const removeFile = (index: number) => setFiles((prev) => prev.filter((_, i) => i !== index));

  // Put `insert` at the caret — or over `range`, a selection captured before a dialog took
  // focus — then restore the caret just after it so typing continues without re-clicking.
  // With no textarea mounted it appends.
  const insertAtCaret = (insert: string, range?: { start: number; end: number }) => {
    const textarea = textareaRef.current;
    if (!textarea) {
      setText((prev) => prev + insert);
      return;
    }
    const value = textarea.value;
    const start = range?.start ?? textarea.selectionStart ?? value.length;
    const end = range?.end ?? textarea.selectionEnd ?? start;
    setText(`${value.slice(0, start)}${insert}${value.slice(end)}`);
    requestAnimationFrame(() => {
      textarea.focus();
      textarea.selectionStart = textarea.selectionEnd = start + insert.length;
    });
  };

  const assetSelection = useAssetRefSelection(assetRefs, setAssetRefs);

  const send = async () => {
    if (isBusy) return;
    const trimmed = text.trim();
    if (!trimmed && !callPrompt && files.length === 0 && assetRefs.length === 0) {
      return;
    }
    // Inside a session view every send is a prompt: it rides as a PROMPT
    // attachment (the host's gate keys on it; the backend synthesizes the body).
    const isPromptSend = !!trimmed && !!liveSessionId;
    const messageBody = isPromptSend ? '' : trimmed;
    const outgoingFiles = isPromptSend ? undefined : files.length > 0 ? files : undefined;
    const extras: NonNullable<Parameters<typeof sendReply>[3]> = isPromptSend
      ? buildSessionStartExtras({
          text: trimmed,
          files,
          sessionId: liveSessionId ?? null,
          turnKind,
        })
      : {};
    if (callPrompt) extras.callPrompt = callPrompt;
    // Assets (skill/agent/markdown/spec) ride as assetReferences.
    if (assetSelection.selectedTypeIds.length > 0) {
      extras.assetReferences = assetSelection.selectedTypeIds;
    }
    // The message this send answers: the one the user picked, else the thread this view writes into.
    const answering = answeredMessageId(replyTo, threadTarget);
    setSending(true);
    setError(null);

    try {
      // Both sends are conversation-scoped; `sendReply` itself throws on a
      // missing id, so this hoists that same failure ahead of the branch and
      // lets both calls take a real string.
      if (!effectiveConversationId) {
        throw new Error('sendReply requires a conversationId');
      }
      if (onSend && !isDraftMode && !liveSessionId) {
        const gate = await ensureCloudLogin();
        if (!gate.ok) {
          setError(gate.error);
          return;
        }
        await onSend(trimmed, files, canMention ? mentionedIn(trimmed, picked) : []);
      } else if (channel) {
        // A channel reply never touches the hub, so it must not drag the user
        // through a Flowpad-Cloud login to send an email. Branch on the CALL
        // only — an early return here would have to restate the cleanup below,
        // and the first version of it restated one quarter of it.
        await sendToChannel(effectiveConversationId, messageBody, agentId, {
          replyToId: answering,
          files: files.length > 0 ? files : undefined,
        });
        onChannelSent?.(messageBody || files.map((f) => f.name).join(', '));
        if (replyTo) onClearReply?.();
      } else {
        // Cloud reply needs an authenticated hub token; otherwise the hub POST
        // 401s and the send fails silently. Route through OAuth first.
        const gate = await ensureCloudLogin();
        if (!gate.ok) {
          setError(gate.error);
          if (isDraftMode) notify.error({ title: gate.error });
          return;
        }
        if (draft) {
          // A reply held for review: send the ROW (backend `send-draft`), so its
          // prompt_completion attachment and session id travel with it and it lands
          // in the guest's session view.
          if (draft.text !== text) {
            draft.text = text;
            await draft.save();
          }
          await draft.sendDraft();
        } else {
          let sent: { id?: string | null };
          // The people tagged with `@name`: those picked from the list whose tag is still in the text.
          const tagged = canMention && !isPromptSend ? mentionedIn(trimmed, picked) : [];
          if (draftKey) {
            // The stored draft IS the message: store what is held now, then send that same row.
            const row = await stored.flush();
            if (!row) throw new Error(t`Could not save the message. Try again.`);
            sent = await row.sendDraft({ replyToId: answering, threadRootId, call: !!callPrompt, mentions: tagged });
            stored.sent();
          } else {
            if (!isPromptSend) {
              if (answering) extras.replyToId = answering;
              else if (threadRootId) extras.threadRootId = threadRootId;
              if (tagged.length > 0) extras.mentions = tagged;
            }
            sent = await sendReply(
              { conversationId: effectiveConversationId },
              messageBody,
              outgoingFiles,
              Object.keys(extras).length > 0 ? extras : undefined,
            );
          }
          if (replyTo) onClearReply?.();
          if (taskItOn && sent.id) {
            onTaskIt?.({
              id: sent.id,
              text: messageBody,
              conversation_id: effectiveConversationId,
              sender_name: localUser?.name ?? null,
            });
          }
        }
      }
      if (!isDraftMode) {
        setText('');
        setFiles([]);
        setAssetRefs([]);
        setTaskItOn(false);
        closePrompt();
        setPicked([]);
        setMentionAt(null);
      }
      // Your own send always brings you to the latest, even if you had scrolled up.
      scrollToLatest?.();
      if (!channel) onSent?.();
    } catch (err: unknown) {
      console.error('[MessageComposer] send failed', err);
      setError(errorMessage(err, t`Failed to send reply.`)); // the server's reason, not axios' status line
      if (isDraftMode) notify.error({ title: t`Failed to send draft` });
    } finally {
      setSending(false);
    }
  };

  // The box is disabled while sending, which drops its focus. Once the send settles (and the box
  // is enabled again — hence an effect, after the commit), hand focus back so the next message or a
  // retry is typed straight away. A draft bubble goes away on send, so it is skipped.
  const wasSending = useRef(false);
  useEffect(() => {
    // Only from <body>: if focus moved elsewhere during a slow send, leave it there.
    const dropped = document.activeElement === document.body;
    if (wasSending.current && !sending && !isDraftMode && dropped) textareaRef.current?.focus();
    wasSending.current = sending;
  }, [sending, isDraftMode]);

  const handleSend = () => void send();
  const closePrompt = () => {
    setPromptCallOn(false);
    setPromptText('');
  };

  useEffect(() => {
    if (!sendQueued) return;
    setSendQueued(false);
    void send();
    // `send` is this render's — the one holding the queued text and files.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [sendQueued]);

  const handleDiscard = async () => {
    if (!draft || isBusy) return;
    if (!window.confirm(t`Discard this draft?`)) return;
    setDiscarding(true);
    try {
      await draft.delete();
      onAfterDiscard?.();
    } catch (err: unknown) {
      console.error('[MessageComposer] discard failed', err);
      notify.error({ title: t`Failed to discard draft` });
    } finally {
      setDiscarding(false);
    }
  };

  // iOS lays the keyboard over the page: once it has opened, bring the box back above it.
  const liftAboveKeyboard = () => {
    const vv = window.visualViewport;
    if (!vv || !isMobile()) return;
    dropLift();
    const lift = () => textareaRef.current?.scrollIntoView({ block: 'end' });
    vv.addEventListener('resize', lift, { once: true });
    dropLiftRef.current = () => vv.removeEventListener('resize', lift);
  };
  const dropLiftRef = useRef<(() => void) | null>(null);
  const dropLift = () => {
    dropLiftRef.current?.();
    dropLiftRef.current = null;
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (mentionRows.length > 0) {
      if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
        e.preventDefault();
        setMentionRow((row) => (row + (e.key === 'ArrowDown' ? 1 : mentionRows.length - 1)) % mentionRows.length);
        return;
      }
      if (e.key === 'Enter' || e.key === 'Tab') {
        e.preventDefault();
        pickMention(mentionRows[Math.min(mentionRow, mentionRows.length - 1)]);
        return;
      }
      if (e.key === 'Escape') {
        e.preventDefault();
        setMentionAt(null);
        return;
      }
    }
    if (submitOnEnter(e) && !e.metaKey && !e.ctrlKey) {
      e.preventDefault();
      handleSend();
    }
  };

  // Attachments travel as a message body only the desktop packs; the hub page sends text.
  const canAttach = !isHubOnly();
  // A channel that takes no files (Tasks, Telegram…) says so the moment a file is dropped or pasted,
  // instead of sending and failing.
  const refusesFiles = !!channel && !channelAcceptsFiles;
  const refuseFiles = () => setError(t`This channel doesn't take files — it was not added. Send text instead.`);

  const onDragOver = (e: React.DragEvent) => {
    e.preventDefault();
    if (!isDisabled && canAttach) setDragging(true);
  };
  const onDragLeave = () => setDragging(false);
  const onDrop = (e: React.DragEvent) => {
    e.preventDefault();
    setDragging(false);
    if (isDisabled || !canAttach || e.dataTransfer.files.length === 0) return;
    if (refusesFiles) refuseFiles();
    else void addFiles(e.dataTransfer.files);
  };

  const handlePaste = async (e: React.ClipboardEvent<HTMLTextAreaElement>) => {
    if (isDisabled || !canAttach) return;
    const pastedImages = imageFilesFromClipboardData(e.clipboardData);
    if (pastedImages.length === 0) return;

    e.preventDefault();
    if (refusesFiles) {
      refuseFiles(); // the text that came with it is left for the person to paste as text
      return;
    }

    // Capture everything off the (pooled) event synchronously — the annotator
    // popup is awaited below and `e` is unusable after the first await. Text
    // that came with the image prefills the caption; if the markup is
    // cancelled, nothing lands — not even that text.
    const textarea = e.currentTarget;
    const start = textarea.selectionStart ?? textarea.value.length;
    const end = textarea.selectionEnd ?? start;
    await addFiles(pastedImages, { initialCaption: e.clipboardData.getData('text/plain'), caret: { start, end } });
  };

  const canSend = (!!text.trim() || !!callPrompt || files.length > 0 || assetRefs.length > 0) && !isDisabled;

  // ── Shared building blocks (identical in both modes) ────────────────────

  const hiddenFileInput = canAttach && (
    <input
      ref={fileInputRef}
      type="file"
      multiple
      className="sr-only"
      disabled={attachmentsDisabled}
      onChange={(e) => {
        void addFiles(e.target.files);
        e.target.value = '';
      }}
    />
  );

  const chooseCredentialForSecureShare = (descriptor: AssetDescriptor) => {
    const typeId = new TypeId(descriptor.typeid);
    setCredentialPickerOpen(false);
    setSecretShareSource(genericEntityShareSource(typeId, { label: displayLabelForDescriptor(descriptor) }));
  };

  /** Emoji stays one click away; the plus menu holds the remaining composer actions. */
  const attachButtons = (
    <>
      {canAttach && (
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <button
              type="button"
              disabled={isDisabled}
              title={t`More actions`}
              aria-label={t`More actions`}
              data-testid="composer-more-actions"
              className={ICON_BUTTON_CLASS}
            >
              <Plus className="h-4 w-4" />
            </button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start" side="top">
            <DropdownMenuItem
              disabled={attachmentsDisabled}
              onSelect={() => fileInputRef.current?.click()}
              data-testid="attach-file-button"
            >
              <Paperclip className="mr-2 h-3.5 w-3.5" />
              <Trans>Attach files</Trans>
            </DropdownMenuItem>
            <DropdownMenuItem
              disabled={assetsDisabled}
              onSelect={() => setAssetPickerOpen(true)}
              data-testid="attach-asset-button"
            >
              <Boxes className="mr-2 h-3.5 w-3.5" />
              <Trans>Attach an asset</Trans>
            </DropdownMenuItem>
            <DropdownMenuItem
              disabled={isDisabled}
              onSelect={() => (effectiveConversationId ? setSecureSendOpen(true) : setCredentialPickerOpen(true))}
              data-testid="composer-secured-transfer"
            >
              <Lock className="mr-2 h-3.5 w-3.5" />
              <Trans>Secured transfer</Trans>
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      )}
      <EmojiPicker
        side="top"
        onPick={insertAtCaret}
        trigger={
          <button
            type="button"
            disabled={isDisabled}
            title={t`Insert emoji`}
            data-testid="insert-emoji-button"
            className={cn(ICON_BUTTON_CLASS, 'max-md:hidden')}
          >
            <Smile className="h-3.5 w-3.5" />
          </button>
        }
      />
    </>
  );

  /** The live-session icon: opens the conversation's live session (starting one when none is
   *  open) — the turns are typed in the session view, never in this box. */
  const hostName = sessionHost?.name?.trim() || t`the other participant`;
  const sessionToggle = liveSessionId ? null : (
    <span title={sessionUnavailableReason ? t`Live session: ${sessionUnavailableReason}` : undefined}>
      <button
        type="button"
        onClick={() => onStartLiveSession?.()}
        disabled={isDisabled || !canStartSession}
        title={
          sessionUnavailableReason
            ? undefined
            : sessionHost?.hasOpenSession
              ? t`Open the live session on ${hostName}'s machine`
              : t`Start a live session on ${hostName}'s machine`
        }
        data-testid="composer-session-toggle"
        className={cn(
          ICON_BUTTON_CLASS,
          'disabled:pointer-events-none',
          sessionHost?.hasOpenSession && 'text-emerald-700 hover:text-emerald-700 dark:text-emerald-300',
        )}
      >
        <MonitorPlay className="h-3.5 w-3.5" />
      </button>
    </span>
  );

  // A prompt call is offered wherever a live session is: the same other machine, run once, async.
  const promptCallToggle = liveSessionId ? null : (
    <span title={sessionUnavailableReason ? t`Prompt request: ${sessionUnavailableReason}` : undefined}>
      <button
        type="button"
        onClick={() => {
          if (promptCallOn) return closePrompt();
          setPromptCallOn(true);
          requestAnimationFrame(() => promptRef.current?.focus());
        }}
        disabled={isDisabled || !canStartSession}
        aria-pressed={promptCallOn}
        title={
          sessionUnavailableReason
            ? undefined
            : promptCallOn
              ? t`Remove prompt`
              : t`Attach a prompt — runs once on ${hostName}'s machine after they approve it`
        }
        data-testid="composer-prompt-call"
        className={cn(
          'flex h-7 shrink-0 items-center gap-1 rounded-md px-1.5 text-xs transition-colors disabled:pointer-events-none disabled:opacity-40',
          promptCallOn
            ? 'border border-violet-500/40 bg-violet-500/10 text-violet-700 dark:text-violet-300'
            : 'text-muted-foreground hover:bg-muted hover:text-foreground',
        )}
      >
        <SquareTerminal className="h-3.5 w-3.5" />
        {promptCallOn && <Trans>Prompt</Trans>}
      </button>
    </span>
  );

  // Offered on the plain reply box only: a channel send returns no message id, a prompt is a run.
  const canTaskIt = !!onTaskIt && !channel && !isDraftMode && !liveSessionId;
  const taskItToggle = canTaskIt ? (
    <button
      type="button"
      onClick={() => setTaskItOn((on) => !on)}
      disabled={isDisabled}
      aria-pressed={taskItOn}
      title={taskItOn ? t`This message will also become a task` : taskItHint()}
      data-testid="composer-task-it"
      className={cn(
        'flex h-7 shrink-0 items-center gap-1 rounded-md px-1.5 text-xs transition-colors disabled:opacity-40',
        taskItOn
          ? 'border border-violet-500/40 bg-violet-500/10 text-violet-700 dark:text-violet-300'
          : 'text-muted-foreground hover:bg-muted hover:text-foreground',
      )}
    >
      <TaskItIcon className="h-3.5 w-3.5" />
      {taskItOn && <Trans>Task</Trans>}
    </button>
  ) : null;

  const sendButton = (
    <button
      type="button"
      onClick={handleSend}
      disabled={!canSend}
      title={t`Send`}
      className="flex h-11 w-11 shrink-0 items-center justify-center rounded-md bg-primary text-primary-foreground transition-colors hover:bg-primary/90 disabled:opacity-40 md:h-7 md:w-7"
    >
      <Send className="h-3.5 w-3.5 rtl:-scale-x-100" />
    </button>
  );

  const chipLists = (
    <>
      {files.length > 0 && (
        <ul className="space-y-1">
          {files.map((f, i) => (
            <PendingFileChip key={`${f.name}-${i}`} file={f} disabled={isDisabled} onRemove={() => removeFile(i)} />
          ))}
        </ul>
      )}
      <AssetRefChips assetRefs={assetRefs} onChange={setAssetRefs} disabled={isDisabled} />
    </>
  );

  // ── Draft mode: editable "Draft" bubble with Discard + Send ─────────────

  if (isDraftMode) {
    const senderName = draft?.sender_name?.trim() || (localUser?.name ?? 'You');
    const initial = (senderName.trim()[0] ?? '?').toUpperCase();
    return (
      <div className="flex gap-2">
        <div className="flex h-8 w-8 shrink-0 items-center justify-center rounded-full bg-emerald-500 text-xs font-semibold text-white">
          {initial}
        </div>
        <div className="flex min-w-0 flex-1 flex-col gap-1.5 rounded-md border border-dashed border-border bg-muted/20 p-2">
          <div className="flex items-center gap-2">
            <span className="text-sm font-semibold text-foreground">{senderName}</span>
            <span className="rounded bg-muted px-1.5 py-0.5 text-[10px] uppercase tracking-wide text-muted-foreground">
              <Trans>Draft</Trans>
            </span>
          </div>

          <div
            onDragOver={onDragOver}
            onDragLeave={onDragLeave}
            onDrop={onDrop}
            className={cn(
              'flex flex-col gap-1.5 rounded-md border border-border bg-background px-2 py-1.5 transition-colors focus-within:border-primary/50',
              dragging && 'border-primary bg-primary/5',
            )}
          >
            <textarea
              ref={textareaRef}
              dir={textDir}
              value={text}
              onChange={(e) => setText(e.target.value)}
              onKeyDown={handleKeyDown}
              onPaste={(e) => void handlePaste(e)}
              placeholder={dragging ? t`Drop files here` : t`Edit your draft…`}
              rows={2}
              disabled={isDisabled}
              className="min-h-[2.5rem] w-full resize-none overflow-y-auto bg-transparent px-1 py-1 text-base text-foreground outline-none placeholder:text-muted-foreground disabled:cursor-not-allowed disabled:opacity-50 md:text-sm"
            />
            <div className="flex items-center gap-1.5">
              {attachButtons}
              <div className="ms-auto flex items-center gap-1.5">
                <button
                  type="button"
                  onClick={() => void handleDiscard()}
                  disabled={isDisabled}
                  title={t`Discard draft`}
                  className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-destructive/10 hover:text-destructive disabled:opacity-40"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </button>
                {sendButton}
              </div>
            </div>
          </div>

          {chipLists}
          {error && <p className="text-xs text-destructive">{error}</p>}
          {hiddenFileInput}
        </div>
      </div>
    );
  }

  // ── Regular reply box ───────────────────────────────────────────────────

  return (
    <div className="space-y-1.5">
      {!replyTo && threadTarget && (
        <div
          className="flex items-center gap-2 rounded border-s-2 border-primary/40 bg-muted/30 px-2 py-1 text-xs text-muted-foreground"
          data-testid="composer-thread-banner"
        >
          <MessagesSquare className="h-3 w-3 shrink-0" />
          <span className="line-clamp-1 break-words">
            <Trans>In thread</Trans> · {threadTarget.title || t`Thread`}
          </span>
        </div>
      )}
      {replyTo && (
        <div
          className="flex items-start gap-2 rounded border-s-2 border-primary/60 bg-muted/40 px-2 py-1 text-xs"
          data-testid="composer-reply-banner"
        >
          <div className="min-w-0 flex-1">
            <span className="font-semibold text-primary/80">
              {replyTo.inThread ? t`Replying in the thread of ${replyTo.sender}` : t`Replying to ${replyTo.sender}`}
            </span>
            <span className="line-clamp-1 break-words text-muted-foreground">{replyTo.text || t`(a file)`}</span>
          </div>
          <button
            type="button"
            onClick={onClearReply}
            title={t`Cancel reply`}
            aria-label={t`Cancel reply`}
            className="text-muted-foreground hover:text-foreground"
          >
            <X className="h-3 w-3" />
          </button>
        </div>
      )}
      {mentionRows.length > 0 && (
        <ul
          role="listbox"
          aria-label={t`Tag someone`}
          data-testid="mention-list"
          className="max-h-48 overflow-y-auto rounded-md border bg-popover p-1 text-sm shadow-md"
        >
          {mentionRows.map((person, i) => (
            <li
              key={person.id}
              role="option"
              aria-selected={i === mentionRow}
              data-testid="mention-option"
              // The textarea keeps focus: a click here must not blur it before the pick lands.
              onMouseDown={(e) => {
                e.preventDefault();
                pickMention(person);
              }}
              onMouseEnter={() => setMentionRow(i)}
              className={cn(
                'cursor-pointer rounded px-2 py-1',
                i === mentionRow ? 'bg-accent text-accent-foreground' : '',
              )}
            >
              @{person.name}
            </li>
          ))}
        </ul>
      )}
      <div
        onDragOver={onDragOver}
        onDragLeave={onDragLeave}
        onDrop={onDrop}
        data-variant={variant}
        className={cn(
          'mb-[var(--sab)] flex flex-col gap-1.5 rounded-md border px-2 py-1.5 transition-colors',
          terminal
            ? 'border-emerald-500/40 bg-background font-mono text-foreground focus-within:border-emerald-500/70 dark:bg-zinc-950 dark:focus-within:border-emerald-400/70'
            : 'border-border bg-background focus-within:border-primary/50',
          dragging && 'border-primary bg-primary/5',
        )}
      >
        <div className="flex items-end gap-2">
          <div className="flex shrink-0 items-center gap-1.5 self-end pb-0.5">
            {attachButtons}
            {/* A phone keeps the box wide: attach and send; the desktop's run toggles stay off it. */}
            <span className="contents max-md:hidden">
              {sessionToggle}
              {promptCallToggle}
            </span>
          </div>
          {terminal && (
            <span className="select-none self-center text-sm text-emerald-600 dark:text-emerald-400" aria-hidden>
              {turnKind === 'command' ? '$' : turnKind === 'control' ? 'ƒ' : '❯'}
            </span>
          )}
          {terminal && offeredKinds && (
            <span
              className="inline-flex shrink-0 items-center self-center overflow-hidden rounded border border-border font-sans text-[10px] font-medium tracking-wide"
              role="radiogroup"
              data-testid="composer-turn-kind"
            >
              {offeredKinds.map((kind, i) => (
                <button
                  key={kind}
                  type="button"
                  role="radio"
                  aria-checked={kind === turnKind}
                  onClick={() => setPickedKind(kind)}
                  data-testid={`composer-turn-kind-${kind}`}
                  className={cn(
                    'px-1.5 py-px uppercase', // a button resets text-transform, so it is set here
                    i > 0 && 'border-s border-border',
                    kind === turnKind
                      ? 'bg-emerald-500/15 text-emerald-700 dark:text-emerald-300'
                      : 'text-muted-foreground hover:text-foreground',
                  )}
                >
                  {kind === 'command' ? (
                    <Trans>Command</Trans>
                  ) : kind === 'control' ? (
                    <Trans>Script</Trans>
                  ) : (
                    <Trans>Prompt</Trans>
                  )}
                </button>
              ))}
            </span>
          )}
          <textarea
            ref={textareaRef}
            dir={textDir}
            value={text}
            onChange={(e) => {
              setText(e.target.value);
              watchMention(e.target.value, e.target.selectionStart);
            }}
            onKeyDown={handleKeyDown}
            onKeyUp={(e) => {
              if (!['ArrowDown', 'ArrowUp', 'Enter', 'Tab', 'Escape'].includes(e.key))
                watchMention(e.currentTarget.value, e.currentTarget.selectionStart);
            }}
            onClick={(e) => watchMention(e.currentTarget.value, e.currentTarget.selectionStart)}
            onFocus={liftAboveKeyboard}
            onBlur={dropLift}
            onPaste={(e) => void handlePaste(e)}
            placeholder={
              dragging
                ? t`Drop files here`
                : promptBoxOpen
                  ? t`Message to ${hostName}…`
                  : (placeholder ?? t`Reply to sender…`)
            }
            rows={1}
            disabled={isDisabled}
            data-testid={terminal ? 'live-session-input' : undefined}
            className={cn(
              'min-h-[1.5rem] min-w-0 flex-1 resize-none overflow-y-auto bg-transparent px-1 py-1 text-base outline-none disabled:cursor-not-allowed disabled:opacity-50 md:text-sm',
              terminal
                ? 'font-mono text-foreground placeholder:text-muted-foreground'
                : 'text-foreground placeholder:text-muted-foreground',
            )}
          />
          <span className="contents max-md:hidden">{taskItToggle}</span>
          {!promptBoxOpen && sendButton}
        </div>
        {promptBoxOpen && (
          <div className="flex items-end gap-2">
            <div
              className="flex min-w-0 flex-1 items-start gap-2 rounded-md border border-violet-500/40 bg-violet-500/10 px-2 py-1 font-mono"
              data-testid="composer-prompt-box"
            >
              <span className="select-none py-1 text-sm text-violet-700 dark:text-violet-300" aria-hidden>
                ❯
              </span>
              <textarea
                ref={promptRef}
                dir={promptDir}
                value={promptText}
                onChange={(e) => setPromptText(e.target.value)}
                onKeyDown={handleKeyDown}
                placeholder={t`Prompt to run on ${hostName}'s machine…`}
                rows={1}
                disabled={isDisabled}
                data-testid="composer-prompt-input"
                className="min-h-[1.5rem] min-w-0 flex-1 resize-none overflow-y-auto bg-transparent px-1 py-1 font-mono text-base text-foreground outline-none placeholder:text-muted-foreground disabled:cursor-not-allowed disabled:opacity-50 md:text-xs"
              />
              <button
                type="button"
                onClick={closePrompt}
                disabled={isDisabled}
                title={t`Remove prompt`}
                aria-label={t`Remove prompt`}
                className="py-1 text-muted-foreground hover:text-foreground"
              >
                <X className="h-3.5 w-3.5" />
              </button>
            </div>
            {sendButton}
          </div>
        )}
      </div>

      {chipLists}
      {error && <p className="text-xs text-destructive">{error}</p>}
      {hiddenFileInput}
      <AssetManagerPopover
        centered
        open={assetPickerOpen}
        onOpenChange={setAssetPickerOpen}
        {...assetSelection}
        searchPlaceholder={t`Search assets…`}
      />
      <AssetManagerPopover
        centered
        open={credentialPickerOpen}
        onOpenChange={setCredentialPickerOpen}
        selectedTypeIds={[]}
        onPick={chooseCredentialForSecureShare}
        onUnpick={() => undefined}
        types={['credential']}
        searchPlaceholder={t`Choose a credential to share securely…`}
      />
      {secureSendOpen && effectiveConversationId && (
        <SecureSendDialog
          conversationId={effectiveConversationId}
          onClose={() => setSecureSendOpen(false)}
          onPickSaved={() => {
            setSecureSendOpen(false);
            setCredentialPickerOpen(true);
          }}
        />
      )}
      {secretShareSource && (
        <ShareToConversationDialog
          open
          onClose={() => setSecretShareSource(null)}
          source={secretShareSource}
          initialShareValues
          initialValuesRoute="secured"
          heading={t`Secured transfer`}
          submitLabel={t`Share secrets`}
        />
      )}
    </div>
  );
}
