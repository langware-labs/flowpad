import { useLingui } from '@lingui/react/macro';
import { LLMSourceRefusal } from '@sdk';

import { labelForWorker, workerOf } from '@src/components/llm-sources/use-llm-sources';
import { Button } from '@src/components/ui/button';

import { closeAsk, openTokenSourceWizard, type SourceAsk, type WizardStep } from './token-source-store';
import { useChoose, useTokenSources } from './use-token-sources';

/**
 * The ways on when an assistant has stopped, the same ones in the dialog and in the chat: its own login,
 * then a budget. One budget is named and used in one click, several open the choice, none offers to add a
 * source. A used-up plan has only the budget, and waiting.
 */
export function SourceButtons({
  ask,
  until,
  onWait,
  compact,
}: {
  ask: SourceAsk;
  /** When a used-up plan resets. */
  until: string;
  /** Absent: the person already chose to wait. */
  onWait?: () => void;
  compact?: boolean;
}) {
  const { t } = useLingui();
  const { login, budgets } = useTokenSources(ask.kind);
  const { choose, busy, error } = useChoose(ask);
  const h = labelForWorker(workerOf(ask.kind));
  const size = compact ? { size: 'sm' as const } : { className: 'w-full' };
  const primary = compact ? size : { size: 'lg' as const, className: 'w-full' };
  const wizard = (step: WizardStep) => {
    closeAsk();
    openTokenSourceWizard({ ...ask, step });
  };

  const [only] = budgets;
  const budget =
    budgets.length > 1
      ? { label: t`Select budget`, id: 'select-budget', go: () => wizard('budget') }
      : only
        ? {
            label: only.left ? t`Use ${only.name} · ${only.left}` : t`Use ${only.name}`,
            id: 'use-budget',
            go: () => void choose(only.source.endpoint_typeid),
          }
        : { label: t`Add another source`, id: 'add-source', go: () => wizard('pick') };

  const own = !login
    ? null
    : login.eligible
      ? { label: t`Use my ${h} login`, id: 'use-login', go: () => void choose(login.endpoint_typeid) }
      : { label: t`Sign in to ${h}`, id: 'signin', go: () => wizard('signin') };
  const wait = onWait && { label: until ? t`Wait until ${until}` : t`Wait`, id: 'wait', go: onWait };
  const planLimit = ask.code === (LLMSourceRefusal.PlanLimit as string);
  const ways = [planLimit ? null : own, budget, planLimit && wait].filter((way) => !!way);

  return (
    <>
      {ways.map((way, i) => (
        <Button
          key={i ? 'other' : 'main'} // the main button keeps its focus when what it offers changes
          {...(i ? size : primary)}
          variant={i ? 'outline' : 'default'}
          disabled={busy}
          onClick={way.go}
          data-testid={`token-source-${way.id}`}
        >
          <span className="truncate">{way.label}</span>
        </Button>
      ))}
      {error && <p className="text-xs text-red-500">{error}</p>}
      {!compact && only && <p className="text-xs text-muted-foreground">{t`Used until you restart Flowpad`}</p>}
    </>
  );
}
