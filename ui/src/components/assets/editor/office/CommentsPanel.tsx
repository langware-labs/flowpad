import { Fragment, useEffect, useRef, useState, type ReactNode } from 'react';
import { Check, RotateCcw, Trash2 } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import { Button } from '@src/components/ui/button';
import { Textarea } from '@src/components/ui/textarea';
import { cn } from '@src/lib/utils';
import { formatTimeAgo } from '@src/utils/format-time-ago';
import type { OfficeKind } from './OfficeFrame';

export interface OfficeComment {
  id: string;
  author: string;
  /** ISO date as the file has it, or null. */
  date: string | null;
  text: string;
}

export interface OfficeThread extends OfficeComment {
  resolved: boolean;
  replies: OfficeComment[];
  /** The commented text: empty once it was removed, null for a comment that is not on a text. */
  quote: string | null;
  /** Where in the file the thread is ("Slide 3"): the heading it is listed under. */
  place?: string;
  /** The file's old comment format has nowhere to say that a thread is resolved. */
  cannotResolve?: boolean;
}

interface CommentsPanelProps<Thread extends OfficeThread> {
  kind: OfficeKind;
  threads: Thread[];
  activeId: string | null;
  readOnly: boolean;
  /** An action is being written into the document. */
  busy?: boolean;
  error: string | null;
  /** What a new comment is being written on, or null. */
  draft: Pick<OfficeThread, 'quote' | 'place'> | null;
  /** How to start a comment, for a document without any. */
  hint: string;
  onSelect: (thread: Thread) => void;
  /** Each answers true once the document holds the change; the text is kept otherwise. */
  onAdd: (text: string) => boolean | Promise<boolean>;
  onCancelDraft: () => void;
  onReply: (thread: Thread, text: string) => boolean | Promise<boolean>;
  onResolve: (thread: Thread, resolved: boolean) => void;
  onDelete: (thread: Thread) => void;
}

function CommentForm({
  label,
  placeholder,
  busy,
  onSubmit,
  onCancel,
  testId,
}: {
  label: string;
  placeholder: string;
  busy?: boolean;
  onSubmit: (text: string) => boolean | Promise<boolean>;
  onCancel: () => void;
  testId: string;
}) {
  const [text, setText] = useState('');
  const ref = useRef<HTMLTextAreaElement | null>(null);
  useEffect(() => ref.current?.focus(), []);
  const submit = async () => {
    if (!text.trim() || busy) return;
    if (await onSubmit(text.trim())) onCancel();
  };
  return (
    <div className="mt-2 space-y-2" onClick={(e) => e.stopPropagation()}>
      <Textarea
        ref={ref}
        value={text}
        aria-label={placeholder}
        placeholder={placeholder}
        className="min-h-[56px] text-sm"
        data-testid={`${testId}-text`}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Escape') onCancel();
          if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) {
            e.preventDefault();
            void submit();
          }
        }}
      />
      <div className="flex justify-end gap-1">
        <Button variant="ghost" size="sm" className="h-7 px-2" onClick={onCancel}>
          <Trans>Cancel</Trans>
        </Button>
        <Button
          size="sm"
          className="h-7 px-2"
          disabled={busy || !text.trim()}
          onClick={() => void submit()}
          data-testid={`${testId}-submit`}
        >
          {label}
        </Button>
      </div>
    </div>
  );
}

function CommentBody({ comment }: { comment: OfficeComment }) {
  return (
    <div>
      <div className="flex items-baseline gap-2">
        <span className="truncate text-xs font-semibold">{comment.author || <Trans>Unknown</Trans>}</span>
        <span className="flex-shrink-0 text-[11px] text-muted-foreground">{formatTimeAgo(comment.date)}</span>
      </div>
      <div dir="auto" className="whitespace-pre-wrap break-words text-sm">
        {comment.text}
      </div>
    </div>
  );
}

/** What a comment is on: the words themselves, under the place they are in. */
function Quote({ children }: { children: ReactNode }) {
  return (
    <div dir="auto" className="line-clamp-2 min-w-0 flex-1 border-s-2 ps-2 text-xs text-muted-foreground">
      {children}
    </div>
  );
}

/** The document's comments beside the page, in document order. */
export function CommentsPanel<Thread extends OfficeThread>(props: CommentsPanelProps<Thread>) {
  const { kind, threads, activeId, readOnly, busy, error, draft } = props;
  const { t } = useLingui();
  const [replyingTo, setReplyingTo] = useState<string | null>(null);
  const activeRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => activeRef.current?.scrollIntoView?.({ block: 'nearest' }), [activeId]);

  return (
    <aside
      className="flex h-full w-72 flex-shrink-0 flex-col overflow-y-auto border-s bg-background p-2 text-foreground"
      aria-label={t`Comments`}
      data-testid={`${kind}-comments`}
    >
      {error && (
        <div
          role="alert"
          className="mb-2 rounded-md border border-destructive bg-destructive/10 p-2 text-xs"
          data-testid={`${kind}-comments-error`}
        >
          {error}
        </div>
      )}
      {draft && (
        <div className="mb-2 rounded-md border border-primary p-2" data-testid={`${kind}-comment-draft`}>
          {draft.place && <div className="mb-1 text-xs font-semibold">{draft.place}</div>}
          {draft.quote && <Quote>{draft.quote}</Quote>}
          <CommentForm
            label={t`Comment`}
            placeholder={t`Write a comment`}
            busy={busy}
            onSubmit={props.onAdd}
            onCancel={props.onCancelDraft}
            testId={`${kind}-comment-new`}
          />
        </div>
      )}
      {!threads.length && !draft && (
        <p className="p-2 text-sm text-muted-foreground">{readOnly ? <Trans>No comments.</Trans> : props.hint}</p>
      )}
      {threads.map((thread, i) => (
        <Fragment key={thread.id}>
          {thread.place && thread.place !== threads[i - 1]?.place && (
            <h3 className="px-1 pb-1 pt-2 text-xs font-semibold">{thread.place}</h3>
          )}
          <div
            ref={thread.id === activeId ? activeRef : undefined}
            className={cn(
              'mb-2 cursor-pointer rounded-md border p-2 hover:bg-muted/50',
              thread.id === activeId && 'border-primary',
              thread.resolved && 'opacity-60',
            )}
            onClick={() => props.onSelect(thread)}
            data-testid={`${kind}-comment`}
            data-resolved={thread.resolved}
            data-active={thread.id === activeId}
          >
            <div className="mb-1 flex items-start gap-1">
              {thread.quote === null ? (
                <div className="flex-1" />
              ) : (
                <Quote>{thread.quote || <Trans>The commented text was removed</Trans>}</Quote>
              )}
              {!readOnly && (
                <div className="flex flex-shrink-0" onClick={(e) => e.stopPropagation()}>
                  {!thread.cannotResolve && (
                    <Button
                      variant="ghost"
                      size="icon"
                      className="h-6 w-6"
                      disabled={busy}
                      title={thread.resolved ? t`Reopen` : t`Resolve`}
                      aria-label={thread.resolved ? t`Reopen` : t`Resolve`}
                      onClick={() => props.onResolve(thread, !thread.resolved)}
                      data-testid={`${kind}-comment-resolve`}
                    >
                      {thread.resolved ? <RotateCcw className="h-3.5 w-3.5" /> : <Check className="h-3.5 w-3.5" />}
                    </Button>
                  )}
                  <Button
                    variant="ghost"
                    size="icon"
                    className="h-6 w-6"
                    disabled={busy}
                    title={t`Delete`}
                    aria-label={t`Delete`}
                    onClick={() => props.onDelete(thread)}
                    data-testid={`${kind}-comment-delete`}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </Button>
                </div>
              )}
            </div>
            <CommentBody comment={thread} />
            {thread.replies.map((reply) => (
              <div key={reply.id} className="mt-2 border-t pt-2" data-testid={`${kind}-comment-reply-item`}>
                <CommentBody comment={reply} />
              </div>
            ))}
            {!readOnly &&
              !thread.resolved &&
              (replyingTo === thread.id ? (
                <CommentForm
                  label={t`Reply`}
                  placeholder={t`Write a reply`}
                  busy={busy}
                  onSubmit={(text) => props.onReply(thread, text)}
                  onCancel={() => setReplyingTo(null)}
                  testId={`${kind}-reply`}
                />
              ) : (
                <button
                  type="button"
                  className="mt-2 text-xs text-primary hover:underline"
                  onClick={(e) => {
                    e.stopPropagation();
                    setReplyingTo(thread.id);
                  }}
                  data-testid={`${kind}-comment-reply`}
                >
                  <Trans>Reply</Trans>
                </button>
              ))}
          </div>
        </Fragment>
      ))}
    </aside>
  );
}
