import { isRemoteControlAssistant, remoteControlMetaOf } from '@sdk';
import { cn } from '@src/lib/utils';

/** One of the assistant's questions: its options, and the one the owner answered with (null until then). */
export interface RemoteControlQuestion {
  options: string[];
  picked: string | null;
}

/**
 * The assistant's questions in a Remote control conversation, by message id, from its messages in
 * order. A question is answered by the owner's NEXT line; when that line is one of the options, it
 * is the picked one.
 */
export function remoteControlQuestionsOf(
  messages: {
    id: string;
    text?: string | null;
    sender_name?: string | null;
    metadata?: Record<string, unknown> | null;
  }[],
): Map<string, RemoteControlQuestion> {
  const questions = new Map<string, RemoteControlQuestion>();
  let open: RemoteControlQuestion | null = null;
  for (const message of messages) {
    const rc = remoteControlMetaOf(message.metadata);
    if (rc?.kind === 'question' && rc.options?.length) {
      open = { options: rc.options, picked: null };
      questions.set(message.id, open);
    } else if (open && !isRemoteControlAssistant(message)) {
      const answer = (message.text ?? '').trim();
      if (open.options.includes(answer)) open.picked = answer;
      open = null;
    }
  }
  return questions;
}

/**
 * A question's options as buttons, under the assistant's line. A click answers with that option —
 * the same as typing it. Once answered the picked one stays filled and none can be pressed again;
 * without `onPick` (the machine is locked) none can be pressed either.
 */
export function RemoteControlOptions({
  question,
  onPick,
}: {
  question: RemoteControlQuestion;
  onPick?: (option: string) => void;
}) {
  if (question.options.length === 0) return null;
  return (
    <div className="ms-10 mt-1.5 flex flex-wrap items-center gap-1.5" data-testid="remote-control-options">
      {question.options.map((option) => {
        const picked = option === question.picked;
        return (
          <button
            key={option}
            type="button"
            disabled={!onPick || question.picked !== null}
            aria-pressed={picked}
            onClick={() => onPick?.(option)}
            className={cn(
              'inline-flex items-center rounded-md border px-3 py-1.5 text-xs font-medium',
              picked
                ? 'border-primary bg-primary text-primary-foreground'
                : 'border-input bg-background text-foreground enabled:hover:bg-accent',
            )}
            data-testid="remote-control-option"
          >
            {option}
          </button>
        );
      })}
    </div>
  );
}
