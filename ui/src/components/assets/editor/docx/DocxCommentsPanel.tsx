import { useEffect, useRef, useState } from 'react';
import { Check, RotateCcw, Trash2 } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import { Button } from '@src/components/ui/button';
import { Textarea } from '@src/components/ui/textarea';
import { cn } from '@src/lib/utils';
import { formatTimeAgo } from '@src/utils/format-time-ago';
import type { DocxComment, DocxThread } from './docx-comments';

interface DocxCommentsPanelProps {
  threads: DocxThread[];
  activeId: string | null;
  readOnly: boolean;
  /** An action is being written into the document. */
  busy: boolean;
  error: string | null;
  /** The text a new comment is being written on, or null. */
  draftQuote: string | null;
  onSelect: (thread: DocxThread) => void;
  /** Each resolves to true once the document holds the change; the text is kept otherwise. */
  onAdd: (text: string) => Promise<boolean>;
  onCancelDraft: () => void;
  onReply: (thread: DocxThread, text: string) => Promise<boolean>;
  onResolve: (thread: DocxThread, resolved: boolean) => void;
  onDelete: (thread: DocxThread) => void;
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
  busy: boolean;
  onSubmit: (text: string) => Promise<boolean>;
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

function CommentBody({ comment }: { comment: DocxComment }) {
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

/** The document's comments beside the page, in document order. */
export function DocxCommentsPanel(props: DocxCommentsPanelProps) {
  const { threads, activeId, readOnly, busy, error, draftQuote } = props;
  const { t } = useLingui();
  const [replyingTo, setReplyingTo] = useState<string | null>(null);
  const activeRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => activeRef.current?.scrollIntoView?.({ block: 'nearest' }), [activeId]);

  return (
    <aside
      className="flex h-full w-72 flex-shrink-0 flex-col overflow-y-auto border-s bg-background p-2 text-foreground"
      aria-label={t`Comments`}
      data-testid="docx-comments"
    >
      {error && (
        <div
          role="alert"
          className="mb-2 rounded-md border border-destructive bg-destructive/10 p-2 text-xs"
          data-testid="docx-comments-error"
        >
          {error}
        </div>
      )}
      {draftQuote !== null && (
        <div className="mb-2 rounded-md border border-primary p-2" data-testid="docx-comment-draft">
          <div dir="auto" className="line-clamp-2 border-s-2 ps-2 text-xs text-muted-foreground">
            {draftQuote}
          </div>
          <CommentForm
            label={t`Comment`}
            placeholder={t`Write a comment`}
            busy={busy}
            onSubmit={props.onAdd}
            onCancel={props.onCancelDraft}
            testId="docx-comment-new"
          />
        </div>
      )}
      {!threads.length && draftQuote === null && (
        <p className="p-2 text-sm text-muted-foreground">
          {readOnly ? (
            <Trans>No comments.</Trans>
          ) : (
            <Trans>No comments yet. Select text in the document to comment on it.</Trans>
          )}
        </p>
      )}
      {threads.map((thread) => (
        <div
          key={thread.id}
          ref={thread.id === activeId ? activeRef : undefined}
          className={cn(
            'mb-2 cursor-pointer rounded-md border p-2 hover:bg-muted/50',
            thread.id === activeId && 'border-primary',
            thread.resolved && 'opacity-60',
          )}
          onClick={() => props.onSelect(thread)}
          data-testid="docx-comment"
          data-resolved={thread.resolved}
          data-active={thread.id === activeId}
        >
          <div className="mb-1 flex items-start gap-1">
            <div dir="auto" className="line-clamp-2 min-w-0 flex-1 border-s-2 ps-2 text-xs text-muted-foreground">
              {thread.quote || <Trans>The commented text was removed</Trans>}
            </div>
            {!readOnly && (
              <div className="flex flex-shrink-0" onClick={(e) => e.stopPropagation()}>
                <Button
                  variant="ghost"
                  size="icon"
                  className="h-6 w-6"
                  disabled={busy}
                  title={thread.resolved ? t`Reopen` : t`Resolve`}
                  aria-label={thread.resolved ? t`Reopen` : t`Resolve`}
                  onClick={() => props.onResolve(thread, !thread.resolved)}
                  data-testid="docx-comment-resolve"
                >
                  {thread.resolved ? <RotateCcw className="h-3.5 w-3.5" /> : <Check className="h-3.5 w-3.5" />}
                </Button>
                <Button
                  variant="ghost"
                  size="icon"
                  className="h-6 w-6"
                  disabled={busy}
                  title={t`Delete`}
                  aria-label={t`Delete`}
                  onClick={() => props.onDelete(thread)}
                  data-testid="docx-comment-delete"
                >
                  <Trash2 className="h-3.5 w-3.5" />
                </Button>
              </div>
            )}
          </div>
          <CommentBody comment={thread} />
          {thread.replies.map((reply) => (
            <div key={reply.id} className="mt-2 border-t pt-2" data-testid="docx-comment-reply-item">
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
                testId="docx-reply"
              />
            ) : (
              <button
                type="button"
                className="mt-2 text-xs text-primary hover:underline"
                onClick={(e) => {
                  e.stopPropagation();
                  setReplyingTo(thread.id);
                }}
                data-testid="docx-comment-reply"
              >
                <Trans>Reply</Trans>
              </button>
            ))}
        </div>
      ))}
    </aside>
  );
}
