import { cn } from '@src/lib/utils';
import {
  AttachFilesButton,
  PickedFileList,
  useAnnotatedAttach,
  usePasteAndDrop,
  usePickedFiles,
} from '@src/components/conversation/FileAttachmentPicker';
import { annotateImageFiles } from '@src/components/image-annotator/annotate-files';
import { Send, Square } from 'lucide-react';
import { useCallback, useEffect, useImperativeHandle, useRef, useState, type ReactNode, type Ref } from 'react';
import { useLingui } from '@lingui/react/macro';
import { caretOnFirstLine, caretOnLastLine, type InputHistory } from '@src/hooks/use-input-history';
import { useTextDirection } from '@src/hooks/use-text-direction';
import { PromptHistoryList } from './PromptHistoryList';
import { readDraft, writeDraft } from './composer-drafts';

/** Lets the owner push text into the composer the user is typing in. */
export interface CompactExecutionInputHandle {
  /** Replace the selection at the caret with `text` (native editing: undoable). */
  insertAtCaret: (text: string) => void;
}

interface CompactExecutionInputProps {
  onSend: (text: string, files?: File[]) => void | Promise<void>;
  disabled?: boolean;
  /** Hold sending and keep the typed text, e.g. while an answer arrives in a chat that does not queue messages. */
  holdSend?: boolean;
  placeholder?: string;
  className?: string;
  /** Optional node rendered between the textarea and the Send button (e.g. a status indicator). */
  statusSlot?: ReactNode;
  /** When true, the agent is mid-turn: show a Stop button; sends enqueue. */
  running?: boolean;
  /** Interrupt the in-flight turn. Presentational only — the pane owns the logic. */
  onStop?: () => void | Promise<void>;
  /** Drop the container's top border + background so it nests inside another ribbon. */
  bare?: boolean;
  /** One rounded row — attach, text, Send — for a composer at the foot of a card. With a `leadingSlot` that starts
   *  the row and attach moves beside Send; `bare`, the row draws no border of its own. */
  inline?: boolean;
  /** Optional node rendered at the start of the row (e.g. a mode pill). */
  leadingSlot?: ReactNode;
  /** Shift+Tab handler (e.g. toggle plan mode). Intercepted before the textarea. */
  onShiftTab?: () => void;
  /**
   * Upload pasted images and dropped files (to the process input dir, opening the
   * Files side tab, etc). Returns one reference line per file — these are inserted
   * into the composer at the caret so they ride along with the next send, mirroring
   * the PTY paste behaviour. Images have been through the annotator by then. Pass it
   * only once there is somewhere to upload to: without it, files are held as chips
   * when `allowAttachments` is on, and not taken otherwise.
   */
  onAttachFiles?: (files: File[]) => Promise<string[] | void> | string[] | void;
  /**
   * Opt-in attachments mode: a "+" picker button and file chips. Picked files are
   * held locally and handed to onSend — the owner uploads them (there may be no
   * process yet to upload into) and rides the reference lines along with the prompt.
   */
  allowAttachments?: boolean;
  /**
   * Prompt-history navigation (ArrowUp/Down at the first/last line browses;
   * a list of past prompts renders under the textarea while browsing when
   * there is more than one entry). The owner holds the `useInputHistory`
   * instance so it can seed from the transcript and record sends.
   */
  history?: InputHistory;
  /**
   * When a send happens while `running` (it will be enqueued), animate a
   * ghost of the composed text shrinking into the queue chip (rendered in
   * `leadingSlot` with data-testid="entity-execution-queue-chip") so the user
   * sees where the prompt went. Skipped under prefers-reduced-motion.
   */
  animateEnqueue?: boolean;
  /**
   * Keep the unsent draft across unmount/remount and across a reload, for the
   * lifetime of this browser tab (see `composer-drafts.ts`). On by default:
   * navigating away from a half-typed prompt and losing it is never the wanted
   * behaviour. Pass false for a composer that must always open empty.
   */
  saveDraft?: boolean;
  /** Put the cursor here when it opens, unless the person is already typing somewhere else. */
  focusOnOpen?: boolean;
  /**
   * Which conversation the draft belongs to — a process id, or a surface
   * identity for a panel that may not have a process yet. Without it there is
   * nothing to tell two composers apart, so persistence stays inert rather
   * than risk one chat's draft appearing in another.
   */
  draftScope?: string;
  handleRef?: Ref<CompactExecutionInputHandle>;
}

/**
 * Textarea + send/stop input for the chat surfaces. Deliberately minimal — no
 * tools panel, codebase connectors, or login flows; file attachments are
 * opt-in via `allowAttachments`. Enter sends; Shift+Enter inserts a newline;
 * Cmd/Ctrl+Enter also sends; Escape stops the in-flight turn. While
 * `running`, a Stop button appears and sends enqueue.
 *
 * The composer owns its draft: given a `draftScope` it stores the text as it is
 * typed and restores it on mount, so navigating away and returning — or
 * reloading the tab — does not lose an unsent prompt.
 */
export function CompactExecutionInput({
  onSend,
  disabled = false,
  holdSend = false,
  placeholder,
  className,
  statusSlot,
  running = false,
  onStop,
  bare = false,
  inline = false,
  onAttachFiles,
  allowAttachments = false,
  leadingSlot,
  onShiftTab,
  history,
  animateEnqueue = false,
  saveDraft = true,
  focusOnOpen = false,
  draftScope,
  handleRef,
}: CompactExecutionInputProps) {
  const { t } = useLingui();
  const scope = saveDraft ? draftScope : undefined;
  const [value, setValue] = useState(() => readDraft(scope));
  const textDir = useTextDirection(value);
  const taRef = useRef<HTMLTextAreaElement>(null);
  const rootRef = useRef<HTMLDivElement>(null);

  // insertText goes through the textarea's own editing path: it replaces the
  // selection, fires `input` (so the controlled value updates) and stays on the
  // undo stack.
  useImperativeHandle(
    handleRef,
    () => ({
      insertAtCaret: (text: string) => {
        const node = taRef.current;
        if (!node || node.disabled) return;
        node.focus();
        document.execCommand('insertText', false, text);
      },
    }),
    [],
  );

  useEffect(() => {
    const typing = document.activeElement?.closest('input, textarea, [contenteditable="true"]');
    if (focusOnOpen && !disabled && !typing) taRef.current?.focus({ preventScroll: true });
  }, [focusOnOpen, disabled]);

  // Persist as the text changes, NOT on unmount: a reload runs no React
  // cleanup, so a draft saved only on the way out would survive navigation and
  // still be lost to F5 — the case this exists for. Keeping it in one effect
  // also leaves all five setValue call sites (typing, paste splice, history
  // browsing) untouched.
  //
  // The scope-swap frame renders the NEW scope with the OLD value, so it must
  // adopt rather than write — otherwise one conversation's text lands under
  // another's key. The outgoing text is already stored: it was written when it
  // was typed.
  //
  // One exception, and it is why the check is `undefined` and not "changed":
  // a scope arriving from undefined is this composer's own identity RESOLVING
  // (the owning panel looks its process up asynchronously), not a move to
  // another conversation. The text on screen belongs to this chat, so it is
  // carried over instead of being wiped by an empty stored draft. Any
  // defined -> defined change IS a real switch and adopts.
  const prevScope = useRef(scope);
  useEffect(() => {
    if (prevScope.current !== scope) {
      const identityResolved = prevScope.current === undefined;
      prevScope.current = scope;
      if (identityResolved && value !== '') {
        writeDraft(scope, value);
        return;
      }
      setValue(readDraft(scope));
      return;
    }
    writeDraft(scope, value);
  }, [scope, value]);

  const picker = usePickedFiles();

  // Autosize the textarea up to ~200px. Keep overflow hidden until the content
  // genuinely exceeds the cap — otherwise the border-box border leaves a ~2px
  // overflow and the browser shows a spurious vertical scrollbar.
  useEffect(() => {
    const ta = taRef.current;
    if (!ta) return;
    ta.style.height = 'auto';
    const full = ta.scrollHeight;
    ta.style.height = `${Math.min(full, 200)}px`;
    ta.style.overflowY = full > 200 ? 'auto' : 'hidden';
  }, [value]);

  // Ghost animation: clone the composed text over the textarea and CSS-shrink
  // it into the queue chip so the user sees where the queued prompt went.
  const runEnqueueAnimation = useCallback((text: string) => {
    if (typeof window === 'undefined') return;
    const reducedMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)');
    if (reducedMotion?.matches) return;
    const ta = taRef.current;
    const target =
      rootRef.current?.querySelector('[data-testid="entity-execution-queue-chip"]') ??
      rootRef.current?.querySelector('[data-queue-chip-anchor]');
    if (!ta || !target) return;
    const from = ta.getBoundingClientRect();
    const to = target.getBoundingClientRect();
    const ghost = document.createElement('div');
    ghost.textContent = text.length > 120 ? `${text.slice(0, 120)}…` : text;
    ghost.setAttribute('data-testid', 'entity-execution-enqueue-ghost');
    Object.assign(ghost.style, {
      position: 'fixed',
      left: `${from.left}px`,
      top: `${from.top}px`,
      width: `${from.width}px`,
      maxHeight: `${from.height}px`,
      overflow: 'hidden',
      padding: '8px 12px',
      borderRadius: '12px',
      border: '1px solid var(--border, rgba(127,127,127,0.4))',
      background: 'var(--background, transparent)',
      fontSize: '13px',
      opacity: '0.9',
      zIndex: '9999',
      pointerEvents: 'none',
      transformOrigin: 'left center',
      transition: 'transform 260ms ease-in, opacity 260ms ease-in',
      willChange: 'transform, opacity',
    } as Partial<CSSStyleDeclaration>);
    document.body.appendChild(ghost);
    const remove = () => ghost.remove();
    ghost.addEventListener('transitionend', remove, { once: true });
    // Lifecycle guard, not a wait: remove the ghost even if transitionend
    // never fires (e.g. the tab is backgrounded mid-animation).
    window.setTimeout(remove, 600);
    requestAnimationFrame(() => {
      const dx = to.left + to.width / 2 - from.left;
      const dy = to.top + to.height / 2 - (from.top + from.height / 2);
      ghost.style.transform = `translate(${dx}px, ${dy}px) scale(0.05)`;
      ghost.style.opacity = '0.2';
    });
  }, []);

  // A files-only send is valid — the ref lines ARE the prompt (files can only
  // be non-empty when allowAttachments is on; every add path is gated).
  const canSend = !holdSend && (!!value.trim() || picker.files.length > 0);

  const send = useCallback(async () => {
    if (!canSend || disabled) return;
    const text = value.trim();
    const files = picker.files;
    setValue('');
    picker.clear();
    history?.exitBrowsing();
    if (running && animateEnqueue && text) runEnqueueAnimation(text);
    await onSend(text, files);
  }, [canSend, value, picker, disabled, onSend, history, running, animateEnqueue, runEnqueueAnimation]);

  // The one way files get in, pasted or dropped; images go through the annotator first. With an
  // owner hook, hand them to the owner (upload + open Files tab), then splice the returned
  // reference line(s) into the text at the caret. Without one (no process to upload into yet)
  // they are chips sent with the text.
  const attachAsChips = useAnnotatedAttach(picker.addFiles, setValue);
  const attachFiles = useCallback(
    (incoming: File[], options?: { initialCaption?: string }) => {
      if (!onAttachFiles) {
        attachAsChips(incoming, options);
        return;
      }
      const ta = taRef.current;
      const start = ta?.selectionStart ?? 0;
      const end = ta?.selectionEnd ?? start;
      const upload = async () => {
        const { files, caption } = await annotateImageFiles(incoming, options);
        const refs = files.length ? ((await onAttachFiles(files)) ?? []) : [];
        // The caption is the user's own prompt text — it follows the refs as-is.
        return refs.length && caption ? [...refs, caption] : refs;
      };
      void upload().then((lines) => {
        // On a line of its own when dropped or pasted right after a word.
        const glued = /\S$/.test((ta?.value ?? '').slice(0, start));
        const insert = lines.length > 0 ? `${glued ? '\n' : ''}${lines.join('\n')}` : null;
        if (insert !== null) {
          setValue((prev) => `${prev.slice(0, start)}${insert}${prev.slice(end)}`);
        }
        // Always hand focus back to the composer — the annotate dialog and the
        // Files drawer opening drop focus to <body>, even on cancel/empty refs.
        requestAnimationFrame(() => {
          const node = taRef.current;
          if (!node) return;
          const caret = start + (insert?.length ?? 0);
          node.focus();
          node.selectionStart = caret;
          node.selectionEnd = caret;
        });
      });
    },
    [onAttachFiles, attachAsChips],
  );
  const { handlePaste, ...drop } = usePasteAndDrop(attachFiles, {
    enabled: !disabled && (allowAttachments || !!onAttachFiles),
  });

  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
      if (onShiftTab && e.key === 'Tab' && e.shiftKey) {
        e.preventDefault();
        onShiftTab();
        return;
      }
      if (e.key === 'Escape') {
        // Escape = stop while a turn is running; otherwise it exits history
        // browsing and restores the stashed draft.
        if (running && onStop) {
          e.preventDefault();
          void onStop();
          return;
        }
        if (history?.browsing) {
          e.preventDefault();
          setValue(history.exitBrowsing());
        }
        return;
      }
      if (history && e.key === 'ArrowUp') {
        if (caretOnFirstLine(e.currentTarget)) {
          e.preventDefault();
          setValue(history.navigateUp(value));
        }
        return;
      }
      if (history && e.key === 'ArrowDown') {
        if (caretOnLastLine(e.currentTarget) && history.browsing) {
          e.preventDefault();
          setValue(history.navigateDown(value));
        }
        return;
      }
      if (e.key === 'Enter' && !e.shiftKey && (!e.nativeEvent.isComposing || e.metaKey || e.ctrlKey)) {
        e.preventDefault();
        void send();
      }
    },
    [onShiftTab, running, onStop, history, value, send],
  );

  const showStop = running && !!onStop;
  // PromptHistoryList itself owns the "only with more than one prompt" rule.
  const showHistoryList = !!history && history.browsing;

  const attachButton = allowAttachments && (
    <AttachFilesButton
      inputId={picker.inputId}
      onFiles={picker.addFiles}
      disabled={disabled}
      title={t`Attach files`}
      testId="entity-execution-attach"
    />
  );
  const textarea = (
    <textarea
      ref={taRef}
      dir={textDir}
      value={value}
      onChange={(e) => setValue(e.target.value)}
      onPaste={handlePaste}
      onKeyDown={handleKeyDown}
      disabled={disabled}
      placeholder={drop.dragging ? t`Drop files here` : (placeholder ?? t`Message the agent…`)}
      rows={1}
      aria-label={t`Message the agent`}
      className={cn(
        'resize-none overflow-y-hidden bg-background outline-none disabled:opacity-50',
        inline
          ? 'min-h-8 min-w-0 flex-1 py-1.5 text-sm'
          : 'min-h-[48px] w-full rounded-xl border px-4 py-3 text-[15px] transition-colors focus:border-primary',
      )}
      data-testid="entity-execution-input"
    />
  );
  const sendControls = (
    <>
      {statusSlot}
      {/* While running, Send stays available for non-empty drafts (it
          enqueues); Stop sits beside it. */}
      {(!showStop || canSend) && (
        <button
          type="button"
          onMouseDown={(e) => {
            e.preventDefault();
            void send();
          }}
          disabled={disabled || !canSend}
          title={showStop ? t`Queue message` : t`Send`}
          aria-label={showStop ? t`Queue message` : t`Send message`}
          className="flex h-8 w-8 flex-shrink-0 items-center justify-center rounded-full bg-primary text-primary-foreground transition-colors hover:bg-primary/90 disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-primary"
          data-testid="entity-execution-send"
        >
          <Send className="h-3.5 w-3.5 rtl:-scale-x-100" />
        </button>
      )}
      {showStop && (
        <button
          type="button"
          onMouseDown={(e) => {
            e.preventDefault();
            void onStop?.();
          }}
          title={t`Stop generating`}
          aria-label={t`Stop generating`}
          className="flex h-8 w-8 flex-shrink-0 items-center justify-center rounded-full bg-muted text-foreground transition-colors hover:bg-destructive hover:text-destructive-foreground"
          data-testid="entity-execution-stop"
        >
          <Square className="h-3.5 w-3.5 fill-current" />
        </button>
      )}
    </>
  );

  return (
    <div
      ref={rootRef}
      {...drop.dropProps}
      className={cn(
        'flex flex-shrink-0 flex-col gap-1.5',
        !bare && 'border-t bg-background px-3 py-2.5',
        drop.dragging && 'rounded-xl ring-1 ring-primary',
        className,
      )}
    >
      <PickedFileList
        files={picker.files}
        rejected={picker.rejected}
        disabled={disabled}
        onRemoveAt={picker.removeAt}
      />
      {inline ? (
        <div
          className={cn(
            'flex items-end gap-2 bg-background px-3 py-1.5',
            !bare && 'rounded-xl border transition-colors focus-within:border-primary',
          )}
        >
          {leadingSlot ?? attachButton}
          {textarea}
          {leadingSlot && attachButton}
          {sendControls}
        </div>
      ) : (
        textarea
      )}
      {showHistoryList && (
        <PromptHistoryList
          entries={history.entries}
          index={history.index}
          onPick={(i) => setValue(history.select(i))}
        />
      )}
      {!inline && (
        <div className="flex min-h-8 items-center justify-between gap-2">
          <div className="flex min-w-0 flex-1 items-center gap-1.5" data-queue-chip-anchor>
            {attachButton}
            {leadingSlot}
          </div>
          <div className="ms-auto flex shrink-0 items-center gap-2">{sendControls}</div>
        </div>
      )}
    </div>
  );
}
