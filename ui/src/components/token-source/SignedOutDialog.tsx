/**
 * The question an assistant asks when what it runs on stopped paying: its login expired, its key was
 * refused, or its plan is used up. Nothing is switched before a person answers.
 *
 * **Opened by the bus** (`agent.no_token_source`, docs/flow-events.md), only for a session this window
 * shows: a run nobody watches stops and waits, it never pops up. A new chat that was refused opens it from
 * `handleLaunchFailure`. A spent Flowpad budget has its own screen (`UpgradeScreen`).
 */
import { connectionManager, type FlowEvent, harnessKindForWorkerType, LLMSourceRefusal } from '@sdk';
import { useOnTag } from '@sdk/react/hooks';
import { Clock, CircleUserRound } from 'lucide-react';
import { useEffect, useRef } from 'react';

import { invalidateLlmFunding, labelForWorker, workerOf } from '@src/components/llm-sources/use-llm-sources';
import { NO_TOKEN_SOURCE_TAG } from '@src/components/upgrade/UpgradeScreen';

import { PauseDialog } from './PauseDialog';
import { pauseWords, resetTime } from './pause-words';
import { SourceButtons } from './SourceButtons';
import { TokenSourceWizard } from './TokenSourceWizard';
import {
  askForSource,
  closeAsk,
  isOpenHere,
  type SourceAsk,
  useAskStore,
  usePausedChats,
  useWizardStore,
} from './token-source-store';
import { useTokenSources } from './use-token-sources';

/** Refusals no source picked here would fix, or that have a screen of their own. */
const NOT_ASKED: ReadonlySet<string> = new Set([
  LLMSourceRefusal.BudgetUsed,
  LLMSourceRefusal.NotInstalled,
  LLMSourceRefusal.CliCrashed,
  LLMSourceRefusal.PinnedElsewhere,
  LLMSourceRefusal.BudgetNotReady,
]);

/** Mounted once at the app root, on a machine that runs assistants. */
export function TokenSourceRoot() {
  const ask = useAskStore((s) => s.payload);
  const wizard = useWizardStore((s) => s.payload);
  useOnTag(NO_TOKEN_SOURCE_TAG, (event: FlowEvent) => {
    const { code = '', worker_type, project_id } = event.data as Record<string, string | undefined>;
    const processId = event.target.split(':')[1] ?? '';
    const kind = harnessKindForWorkerType(worker_type);
    if (kind && !NOT_ASKED.has(code) && isOpenHere(processId)) {
      askForSource({ kind, code, processId, projectId: project_id });
    }
  });
  // A source picked in another window.
  useEffect(() => {
    connectionManager.on('on_llm_config_msg', invalidateLlmFunding);
    return () => void connectionManager.off('on_llm_config_msg', invalidateLlmFunding);
  }, []);
  return (
    <>
      {ask && <SignedOutDialog key={ask.processId ?? ask.kind} ask={ask} />}
      {wizard && <TokenSourceWizard ask={wizard} />}
    </>
  );
}

function SignedOutDialog({ ask }: { ask: SourceAsk }) {
  const { current } = useTokenSources(ask.kind);
  const said = usePausedChats((s) => (ask.processId ? s.waiting[ask.processId]?.said : '')) ?? '';
  const planLimit = ask.code === (LLMSourceRefusal.PlanLimit as string);
  const until = planLimit ? resetTime(said) : '';
  const { title, text } = pauseWords(
    ask.code ?? '',
    labelForWorker(workerOf(ask.kind)),
    ask.retry ? 'starting' : 'running',
    until,
  );

  // Answered elsewhere: close. Only after "nothing pays" was SEEN here, since the record this opened
  // over may predate the refusal.
  const seenNone = useRef(false);
  useEffect(() => {
    if (planLimit) return;
    if (!current) seenNone.current = true;
    else if (seenNone.current) closeAsk();
  }, [current, planLimit]);

  return (
    <PauseDialog
      icon={planLimit ? Clock : CircleUserRound}
      title={title}
      text={text}
      testId="token-source-dialog"
      onClose={closeAsk}
    >
      <div className="flex w-full flex-col gap-2">
        <SourceButtons ask={ask} until={until} onWait={closeAsk} />
      </div>
    </PauseDialog>
  );
}
