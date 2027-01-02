import {
  ActionInfo,
  dataManager,
  ExitCode,
  PROCESS_CALL_TYPE,
  type ProjectChoice,
  RETURNED_VALUE_TYPE,
  type FlowMessage,
  type ProcessCall,
  type ReturnedValue,
} from '@sdk';
import { carriedValue } from '@sdk/entities/flow-message';
import { withProject } from '@src/components/workers/ask-project';

/** good: it did the job · bad: it ran and says it could not · error: the run itself broke · declined: never ran. */
export type CallOutcome = 'good' | 'bad' | 'error' | 'declined';

export function processCallOf(fm: FlowMessage | null | undefined): ProcessCall | null {
  return carriedValue<ProcessCall>(fm?.attachment, PROCESS_CALL_TYPE)?.value ?? null;
}

/** Read off the answer's FIELDS — never its sentence. */
export function callOutcome(answer: ReturnedValue): CallOutcome {
  if (answer.exit_code === ExitCode.OK) return 'good';
  if (answer.exit_code === ExitCode.REFUSED) return 'declined';
  return answer.reported ? 'bad' : 'error';
}

/** A conversation's calls and answers, parsed in one pass per update: the call each message
 *  carries, each call's answer, and the messages carrying an answer — which the feed hides
 *  (an answer renders on its call's card). `unanswered`: some call still waits or runs. */
export function indexCalls(fms: Iterable<FlowMessage>): {
  callByMessage: Map<string, ProcessCall>;
  answerByCall: Map<string, ReturnedValue>;
  answerMessageIds: Set<string>;
  unanswered: boolean;
} {
  const callByMessage = new Map<string, ProcessCall>();
  const answerByCall = new Map<string, ReturnedValue>();
  const answers: Array<[messageId: string, callId: string]> = [];
  for (const fm of fms) {
    if (!fm.id) continue;
    const call = processCallOf(fm);
    if (call) callByMessage.set(fm.id, call);
    const answer = carriedValue<ReturnedValue>(fm.attachment, RETURNED_VALUE_TYPE);
    if (answer) {
      answerByCall.set(answer.id, answer.value);
      answers.push([fm.id, answer.id]);
    }
  }
  // An answer folds onto its call's card only when that call is in this conversation. A returned value with no
  // call here (an IT machine's reply) is a message in its own right and stays in the feed.
  const callIds = new Set([...callByMessage.values()].map((c) => c.call_id));
  const answerMessageIds = new Set(answers.filter(([, callId]) => callIds.has(callId)).map(([id]) => id));
  const unanswered = [...callByMessage.values()].some((c) => !answerByCall.has(c.call_id));
  return { callByMessage, answerByCall, answerMessageIds, unanswered };
}

export type CallDecision = 'approve' | 'decline' | 'stop';

/** The receiver's answer to a call: run it once (asked for a project when the conversation has none), refuse it, or stop
 *  it mid-run. Null: they closed the question, so nothing ran. */
export function decideProcessCall(conversationId: string, messageId: string, decision: CallDecision) {
  const action = new ActionInfo('process-call', 'conversation', conversationId, 'POST');
  return withProject((choice?: ProjectChoice) => {
    action.bodyParameters = { message_id: messageId, decision, ...choice };
    return dataManager.callAction<unknown, { status: string }>(action);
  });
}

/** The calls running on this machine — so a card that reloads mid-run still says "working…". */
export async function runningProcessCalls(conversationId: string): Promise<string[]> {
  const action = new ActionInfo('process-call-status', 'conversation', conversationId, 'POST');
  const data: { running?: unknown } | null = await dataManager.callAction(action);
  return Array.isArray(data?.running) ? data.running.filter((x): x is string => typeof x === 'string') : [];
}
