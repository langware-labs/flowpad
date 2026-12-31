import { LLMFundingKind, type AgenticProcess, type SourceNotice, harnessKindForWorkerType } from '@sdk';
import { useLingui } from '@lingui/react/macro';

import { endpointOf, labelForWorker, useLlmSources, workerOf } from '@src/components/llm-sources/use-llm-sources';

import { openTokenSourceWizard } from './token-source-store';
import { providerName } from './TokenSourceWizard';

/**
 * The source picked since this chat's last turn, when its next turn will run on another one than the last did.
 * Nothing when nobody picked one: a chat opened after a restart says nothing until it runs.
 */
export function PickedSourceLine({ process }: { process: AgenticProcess }) {
  const { status } = useLlmSources();
  const kind = harnessKindForWorkerType(process.worker_type) ?? '';
  const pick = status?.resolved[kind];
  const last = process.source_notice?.endpoint_typeid;
  if (process.llm_endpoint_typeid || !pick || !last || !status?.chosen?.[kind]) return null;
  if (pick.endpoint_typeid === last) return null;
  const endpoint = endpointOf(status, pick);
  const notice: SourceNotice = {
    at: '',
    endpoint_typeid: pick.endpoint_typeid,
    name: pick.name,
    kind: endpoint?.kind ?? '',
    provider: endpoint?.provider ?? '',
    previous: last,
    until_restart: true,
  };
  return <NowUsingLine process={process} notice={notice} />;
}

/** "Now using Team budget until you restart Flowpad · Change": a chat says when what pays for it changed. */
export function NowUsingLine({ process, notice }: { process: AgenticProcess; notice: SourceNotice }) {
  const { t } = useLingui();
  const kind = harnessKindForWorkerType(process.worker_type) ?? '';
  const h = labelForWorker(workerOf(kind));
  const login = notice.kind === (LLMFundingKind.Device as string);
  const provider = providerName(notice.provider);
  const lasting = login || !notice.until_restart;
  const isKey = notice.kind === (LLMFundingKind.ApiKey as string);
  const text = login
    ? t`Now using your ${h} login`
    : isKey
      ? lasting
        ? t`Now using your ${provider} API key`
        : t`Now using your ${provider} API key until you restart Flowpad`
      : lasting
        ? t`Now using ${notice.name}`
        : t`Now using ${notice.name} until you restart Flowpad`;
  return (
    <div
      className="flex items-center justify-center gap-2 px-3 py-1 text-xs text-muted-foreground"
      data-testid="now-using"
    >
      <span>{text}</span>
      {!login && notice.previous && (
        <button
          type="button"
          className="underline underline-offset-2 hover:text-foreground"
          data-testid="now-using-change"
          onClick={() =>
            openTokenSourceWizard({ kind, processId: process.id, projectId: process.project_id ?? undefined })
          }
        >
          {t`Change`}
        </button>
      )}
    </div>
  );
}
