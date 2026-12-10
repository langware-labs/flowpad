import { FlowData, FlowDataType, FlowElementTypes, type Agent } from '@sdk';
import { useDataStreamText } from '@sdk/react/hooks';
import { DotPulse } from '@src/components/dot-pulse';
import { workerIcon, workerLabel } from '@src/components/lens-viewer/shared/transcript-features/transcript-utils';
import { AgentSignature } from '@src/components/agents/AgentSignature';
import { MarkdownView } from '@src/components/markdown-view';
import { useLinkHandlers } from '@src/components/links/LinkHandlersContext';
import { translateCliMessage } from '@src/i18n/cli-messages';
import { cn } from '@src/lib/utils';
import { formatTimeAgo } from '@src/utils/format-time-ago';
import { User } from 'lucide-react';
import React, { useMemo } from 'react';
import { useLingui } from '@lingui/react/macro';

interface ExecutionMessageProps {
  flowData: FlowData;
  isUser: boolean;
  animateIn?: boolean;
  collapsible?: boolean;
  className?: string;
  /** Assistant vendor (claude_code/codex/copilot) — picks the worker icon + label. */
  worker?: string;
  /**
   * The Agent this process runs AS (`useLaunchingAgent`). When present the
   * assistant turn is signed by the agent — its avatar and name — not by the
   * vendor: the vendor is plumbing, the agent is who is talking.
   */
  agent?: Agent | null;
}

const ExecutionMessage: React.FC<ExecutionMessageProps> = ({
  flowData,
  isUser,
  animateIn = false,
  className,
  worker,
  agent,
}) => {
  const { t } = useLingui();
  const links = useLinkHandlers();
  // Determine if this message type should stream
  // Must check both elementType AND dataType since useDataStreamText only supports string data
  const messageTypes: string[] = [FlowElementTypes.TEXT, FlowElementTypes.CHAT, FlowElementTypes.USER_MESSAGE];
  const shouldStream =
    flowData && messageTypes.includes(flowData.elementType) && !isUser && flowData.dataType === FlowDataType.String;

  // Use hook for streaming updates - hook handles event subscription internally
  const streamState = useDataStreamText(shouldStream ? flowData : null);

  // Calculate current content based on streaming state
  const currentContent = useMemo(() => {
    if (!flowData) {
      return '';
    }
    if (!shouldStream) {
      // For non-streaming content (user messages), use FlowData content directly
      return flowData.content;
    }

    // For streaming content, use partial content while streaming, then final content
    if (streamState.isStreaming && streamState.partialContent) {
      return streamState.partialContent;
    }

    return flowData.content;
  }, [flowData, shouldStream, streamState.isStreaming, streamState.partialContent]);

  const isStreaming = shouldStream && streamState.isStreaming;

  // Early return if flowData is undefined or content is empty
  if (!flowData || !currentContent.trim()) {
    return null;
  }

  // Stacked, left-aligned turns (ChatGPT / Gemini / Claude-Code style): a leading
  // identity row (colored icon + name) over the message body — no left/right
  // bubble split. User = blue, worker = emerald, so the two read distinctly.
  const name = isUser ? t`You` : agent ? agent.displayName : workerLabel(worker);
  const WorkerIcon = workerIcon(worker);
  const nameNode = (
    <span className="text-[13px] font-semibold text-foreground" data-testid="execution-message-name">
      {name}
    </span>
  );
  // An optimistic echo's `timestamp` is an ordering key (may be the process's creation); `submittedAt` is when it was sent.
  const sentAt = new Date(flowData.submittedAt ?? flowData.timestamp);
  const hasTime = !Number.isNaN(sentAt.getTime());
  const timeNode = hasTime ? (
    <span
      className="text-[11px] tabular-nums text-muted-foreground"
      title={sentAt.toLocaleString()}
      data-testid="execution-message-time"
    >
      {sentAt.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' })} · {formatTimeAgo(sentAt)}
    </span>
  ) : null;
  const accent = isUser
    ? { circle: 'bg-blue-500/15 text-blue-600 dark:text-blue-400', body: 'text-blue-700 dark:text-blue-200' }
    : { circle: 'bg-emerald-500/15 text-emerald-600 dark:text-emerald-400', body: 'text-foreground' };

  return (
    <div
      className={cn('py-2.5', animateIn && 'animate-fade-in opacity-0', className)}
      data-testid="execution-message"
      data-role={isUser ? 'user' : 'assistant'}
      aria-live={isStreaming ? 'polite' : undefined}
    >
      <div className="mb-1 flex items-center gap-2">
        {!isUser && agent ? (
          <AgentSignature agent={agent} />
        ) : (
          <>
            <span className={cn('flex h-5 w-5 shrink-0 items-center justify-center rounded-full', accent.circle)}>
              {isUser ? <User className="h-3 w-3" /> : <WorkerIcon className="h-3 w-3" />}
            </span>
            {nameNode}
          </>
        )}
        {timeNode}
      </div>
      <div
        className={cn(
          'min-w-0 break-words ps-7 text-[15px] leading-7',
          // A user's Enter is a line break, not markdown's soft wrap that joins lines.
          isUser && '[&_p]:whitespace-pre-line',
          accent.body,
        )}
      >
        {/*
          Worker messages pass through the CLI-sentence whitelist: a signed-out
          Claude Code answers "Not logged in · Please run /login", which is the
          one error the user can act on and so the one worth reading in their own
          language. Anything not on the whitelist renders exactly as written, and
          a user's own message is never rewritten.
        */}
        <MarkdownView
          value={isUser ? currentContent : translateCliMessage(currentContent)}
          compact
          links={links}
          typedListNumbers
          rawHtml={!isUser}
        />
        {isStreaming && (
          <span className="mt-1 inline-flex" aria-label={t`Assistant is responding`}>
            <DotPulse />
          </span>
        )}
      </div>
    </div>
  );
};

export default ExecutionMessage;
