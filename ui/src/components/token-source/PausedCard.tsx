import { LLMSourceRefusal, type AgenticProcess, harnessKindForWorkerType } from '@sdk';
import { useLingui } from '@lingui/react/macro';
import { AlertTriangle } from 'lucide-react';
import type { ReactNode } from 'react';
import { useEffect, useRef, useState } from 'react';

import { labelForWorker, workerOf } from '@src/components/llm-sources/use-llm-sources';
import { Button } from '@src/components/ui/button';

import { pauseWords, resetTime } from './pause-words';
import { SourceButtons } from './SourceButtons';
import { continueAfterChoice, setWaiting } from './token-source-store';
import { useTokenSources } from './use-token-sources';

/** The amber card a chat shows for a turn that could not run. */
export function NoticeCard({ title, text, children }: { title: string; text: string; children?: ReactNode }) {
  return (
    <div
      role="alert"
      data-testid="worker-unavailable-notice"
      className="mx-3 my-2 rounded-xl border border-amber-500/30 bg-amber-500/[0.07] p-3 shadow-sm"
    >
      <div className="flex items-start gap-2.5">
        <span className="mt-0.5 rounded-full bg-amber-500/15 p-1.5 text-amber-600 dark:text-amber-400">
          <AlertTriangle className="h-4 w-4" aria-hidden="true" />
        </span>
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium text-foreground">{title}</p>
          <p className="mt-0.5 whitespace-pre-wrap text-xs leading-relaxed text-muted-foreground">{text}</p>
          {children && <div className="mt-2.5 flex flex-wrap items-center gap-2">{children}</div>}
        </div>
      </div>
    </div>
  );
}

/** Holds the chat's refused message until a source is picked: the dialog and the card send the same one. */
export function useWaitingMessage(
  process: AgenticProcess | null | undefined,
  turn: string | null,
  said: string,
  send: () => Promise<unknown>,
): void {
  const id = process?.id;
  const sendRef = useRef(send);
  sendRef.current = send;
  useEffect(() => {
    if (!id || !turn) return;
    setWaiting(id, { turn, said, send: () => sendRef.current() });
    return () => setWaiting(id, null);
  }, [id, turn, said]);
}

/** A paused chat: why, and the ways on. Once something can pay again (picked for another chat of the
 *  project, or signed in elsewhere) the one way on is Retry. */
export function PausedCard({
  process,
  code,
  turn,
  said = '',
  send,
}: {
  process: AgenticProcess;
  code: string;
  /** Identifies the refused turn. */
  turn: string;
  said?: string;
  send: () => Promise<unknown>;
}) {
  const { t } = useLingui();
  const kind = harnessKindForWorkerType(process.worker_type) ?? '';
  const { current } = useTokenSources(kind);
  const [waits, setWaits] = useState(false);
  useWaitingMessage(process, turn, said, send);
  const planLimit = code === (LLMSourceRefusal.PlanLimit as string);
  const until = planLimit ? resetTime(said) : '';
  const { title, text } = pauseWords(code, labelForWorker(workerOf(kind)), 'waiting', until);
  const payable = current && !(planLimit && current.endpoint_typeid === process.resolved_llm_endpoint_typeid);
  return (
    <NoticeCard title={title} text={text}>
      {payable ? (
        <Button
          size="sm"
          data-testid="token-source-retry"
          onClick={() => void continueAfterChoice({ processId: process.id }).catch(console.error)}
        >
          {t`Retry`}
        </Button>
      ) : (
        <SourceButtons
          compact
          ask={{ kind, code, processId: process.id, projectId: process.project_id ?? undefined }}
          until={until}
          onWait={waits ? undefined : () => setWaits(true)}
        />
      )}
    </NoticeCard>
  );
}
