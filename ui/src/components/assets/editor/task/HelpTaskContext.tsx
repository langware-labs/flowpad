import type { ReactNode } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { File, MessageSquare, UserRoundCheck } from 'lucide-react';
import { attachmentDataString, type FlowMessage, HELP_REQUEST_FILE, type Task, taskReporter } from '@sdk';
import { isImagePromptFileAttachment } from '@src/components/conversation/attachment-actions/prompt-attachment';
import { isDownloadableFileAttachment } from '@src/components/conversation/attachment-url';
import { DiagnosisAvailabilityLine, DiagnosisSummary } from '@src/components/conversation/DiagnosisSummary';
import { EntityChip } from '@src/components/conversation/EntityChip';
import { useTaskPeople } from '@src/components/task-bar/task-people';
import { useFlowMessageAttachments } from '@src/components/conversation/useMessageAttachments';
import { useHelpRequestDiagnosis } from '@src/components/conversation/use-help-request-diagnosis';
import { Button } from '@src/components/ui/button';
import { valueKindMeta } from '@src/components/value-viewer/useValueKind';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { formatDay } from '@src/utils/format-time-ago';

/**
 * What a help task (`kind: vibe`) shows of the request it came from, on the task's own page: who asked,
 * the one way to the conversation, the diagnosis as its context, and the request's files. Everything is
 * read from the conversation and the request's message — the task holds none of it. Answering, forwarding
 * and installing a file stay where they are, in the conversation.
 */

const SECTION_LABEL = 'text-[10px] font-medium uppercase tracking-wide text-muted-foreground';

/** Who asked, and when — beside the owner. */
export function AskedByChip({ task }: { task: Task }) {
  const people = useTaskPeople();
  const reporter = taskReporter(task);
  if (!reporter) return null;
  const who = people.name(reporter);
  const when = formatDay(task.created_date);
  return (
    <span
      className="flex items-center gap-1.5 rounded-full border border-foreground/20 bg-muted px-2.5 py-1 text-xs text-foreground"
      title={reporter.email || undefined}
      data-testid="task-asked-by"
    >
      <UserRoundCheck className="h-3.5 w-3.5" />
      <Trans>Asked by: {who}</Trans>
      {when && ` · ${when}`}
    </span>
  );
}

export function OpenConversationButton({ conversationId }: { conversationId: string }) {
  const { navigation } = useDockNavigation();
  return (
    <Button
      variant="outline"
      size="sm"
      className="self-start"
      onClick={() => navigation.openDock(DockPointer.forConversation(conversationId))}
      data-testid="task-open-conversation"
    >
      <MessageSquare />
      <Trans>Open conversation</Trans>
    </Button>
  );
}

/** A task that lives in a conversation is discussed there: the comment box would start a second,
 *  hidden thread, so it is a way into the conversation instead. */
export function DiscussInConversation({ conversationId }: { conversationId: string }) {
  const { navigation } = useDockNavigation();
  return (
    <div
      className="flex items-center gap-2 rounded-md border px-3 py-2 text-sm"
      data-testid="task-discuss-in-conversation"
    >
      <span className="flex-1 text-muted-foreground">
        <Trans>This task is discussed in its conversation</Trans>
      </span>
      <Button
        variant="outline"
        size="sm"
        className="border-primary text-primary"
        onClick={() => navigation.openDock(DockPointer.forConversation(conversationId))}
      >
        <Trans>Message about this task →</Trans>
      </Button>
    </div>
  );
}

/**
 * The request's diagnosis as the task's context; `fallback` (the plain description) shows while there is
 * none, with a line saying whether one is coming. A received request's diagnosis is a file of its message: the hook reads again once that lands.
 */
export function HelpTaskContextSection({ conversationId, fallback }: { conversationId: string; fallback: ReactNode }) {
  const [state] = useHelpRequestDiagnosis(conversationId);
  if (!state?.availability) return <>{fallback}</>;
  if (!state.diagnosis && !state.finding) {
    return (
      <>
        {fallback}
        <div className="px-6 py-2 text-sm">
          <DiagnosisAvailabilityLine availability={state.availability} />
        </div>
      </>
    );
  }
  return (
    <div className="flex flex-col" data-testid="task-context">
      <div className="flex items-center gap-1.5 border-b px-6 py-1.5">
        <span className={SECTION_LABEL}>
          <Trans>Context</Trans>
        </span>
      </div>
      <div className="flex flex-col gap-1 px-6 py-3 text-sm">
        <DiagnosisSummary state={state} fix />
      </div>
    </div>
  );
}

/**
 * The files the request's message carries, by name (its own carrier file is plumbing); nothing when it
 * carries none. A value of a kind is named by its kind once it is on this machine, as its chip in the
 * conversation is. A click opens the conversation, where files are downloaded and reviewed.
 */
export function RequestFiles({ message, conversationId }: { message: FlowMessage | null; conversationId: string }) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const staged = useFlowMessageAttachments(message?.id);
  const names = (message?.attachment ?? [])
    .filter((attachment) => isDownloadableFileAttachment(attachment) || isImagePromptFileAttachment(attachment))
    .map((attachment) => attachmentDataString(attachment).split('/').pop() ?? '')
    .filter((name) => name && name !== HELP_REQUEST_FILE);
  if (names.length === 0) return null;
  return (
    <div className="flex flex-col" data-testid="task-request-files">
      <div className="flex items-center gap-1.5 border-b px-6 py-1.5">
        <span className={SECTION_LABEL}>
          <Trans>Request files</Trans>
        </span>
      </div>
      <div className="flex flex-wrap items-center gap-1.5 px-6 py-3">
        {names.map((name) => {
          const kind = staged.find((row) => row.name === name)?.value_kind;
          const value = kind ? valueKindMeta(kind) : null;
          return (
            <EntityChip
              key={name}
              entity={{ type: 'file', name: value?.label ?? name, icon: value?.Icon ?? File }}
              title={t`Open in the conversation`}
              onClick={() => navigation.openDock(DockPointer.forConversation(conversationId))}
            />
          );
        })}
      </div>
    </div>
  );
}
