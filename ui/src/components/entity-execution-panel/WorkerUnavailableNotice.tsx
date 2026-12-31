import { type AgenticProcess, type FlowData, harnessKindForWorkerType, LLMFundingKind, LLMSourceRefusal } from '@sdk';
import { useLingui } from '@lingui/react/macro';

import { resendPrompt } from '@src/components/launch-failure/LaunchFailureCard';
import { NoticeCard, PausedCard, useWaitingMessage } from '@src/components/token-source/PausedCard';
import { pauseWords } from '@src/components/token-source/pause-words';
import { continueAfterChoice } from '@src/components/token-source/token-source-store';
import { useTokenSources } from '@src/components/token-source/use-token-sources';
import { Button } from '@src/components/ui/button';
import { openUpgradeScreen } from '@src/components/upgrade/upgrade-store';
import { WorkerTypeSelect } from '@src/components/workers/WorkerTypeSelect';
import { normalizeWorkerType, type WorkerType } from '@src/components/workers/worker-types';
import { workerLabel } from '@src/components/lens-viewer/shared/transcript-features/transcript-utils';

interface WorkerUnavailablePayload {
  message?: unknown;
  worker_type?: unknown;
}

/** Limits of a vendor's own plan, or of the login behind it: what the person picks next is a token source. */
const SOURCE_GONE: Record<string, LLMSourceRefusal> = {
  signed_out: LLMSourceRefusal.SignedOut,
  quota_exhausted: LLMSourceRefusal.PlanLimit,
};

export function WorkerUnavailableNotice({
  flowData,
  worker,
  onWorkerChange,
  process,
  waitingPrompt = null,
}: {
  flowData: FlowData;
  worker?: string;
  onWorkerChange?: (worker: WorkerType) => void | Promise<void>;
  process?: AgenticProcess | null;
  /** The message this refusal holds back; null once the chat moved on. */
  waitingPrompt?: string | null;
}) {
  const { t } = useLingui();
  const payload =
    flowData.data && typeof flowData.data === 'object' ? (flowData.data as WorkerUnavailablePayload) : null;
  const workerType =
    typeof payload?.worker_type === 'string' ? payload.worker_type : (flowData.attributes['worker-type'] ?? worker);
  const unavailableWorker = normalizeWorkerType(workerType);
  const payloadMessage = typeof payload?.message === 'string' ? payload.message.trim() : '';
  const textMessage = typeof flowData.data === 'string' ? flowData.data.trim() : '';
  const said = payloadMessage || textMessage;
  const reason = flowData.attributes['reason'];
  const turn = flowData.timestamp ?? said;
  const send = () => resendPrompt(process!, waitingPrompt ?? '');
  // The hub budget that was paying is spent. The vendor's sentence ("API Error: … 429 …") says
  // nothing a person can act on, so this case has its own words and its own way out.
  const outOfTokens = reason === 'budget_used';
  useWaitingMessage(process, outOfTokens && waitingPrompt ? turn : null, said, send);
  const kind = harnessKindForWorkerType(unavailableWorker) ?? '';
  const { status, current } = useTokenSources(kind);

  // Only the assistant's own login has a plan to run out or a sign-in to renew.
  const ranOn = status?.endpoints[process?.resolved_llm_endpoint_typeid ?? '']?.kind;
  const keyPaid = ranOn === (LLMFundingKind.ApiKey as string);
  // The provider's one word for both: it refused the key, or the login is over.
  const code = reason === 'signed_out' && keyPaid ? LLMSourceRefusal.KeyRejected : SOURCE_GONE[reason];
  if (code && process && (code !== LLMSourceRefusal.PlanLimit || ranOn === (LLMFundingKind.Device as string))) {
    if (waitingPrompt) return <PausedCard process={process} code={code} turn={turn} said={said} send={send} />;
    return <NoticeCard title={pauseWords(code, workerLabel(unavailableWorker), 'waiting', '').title} text={said} />;
  }

  const message = outOfTokens
    ? t`Your Flowpad budget is used up. Upgrade to keep going — your work is saved.`
    : said || t`This worker cannot continue the chat right now.`;
  const ask = { kind, processId: process?.id, projectId: process?.project_id ?? undefined };
  // Another source was picked for the project since: what is left is to send the message.
  const payable = !!waitingPrompt && !!current && current.endpoint_typeid !== process?.resolved_llm_endpoint_typeid;

  return (
    <NoticeCard
      title={outOfTokens ? t`You're out of tokens` : t`${workerLabel(unavailableWorker)} is unavailable`}
      text={message}
    >
      {outOfTokens &&
        (payable ? (
          <Button
            size="sm"
            onClick={() => void continueAfterChoice(ask).catch(console.error)}
            data-testid="token-source-retry"
          >
            {t`Retry`}
          </Button>
        ) : (
          <Button size="sm" onClick={() => openUpgradeScreen(ask)} data-testid="worker-unavailable-upgrade">
            {t`Upgrade`}
          </Button>
        ))}
      <span className="text-xs text-muted-foreground">{t`Choose another worker`}</span>
      <WorkerTypeSelect
        value={unavailableWorker}
        onChange={(next) => onWorkerChange?.(next)}
        disabled={!onWorkerChange}
        testId="worker-unavailable-worker-select"
        triggerClassName="border-amber-500/30 bg-background/80"
      />
    </NoticeCard>
  );
}
