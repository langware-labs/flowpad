/**
 * What an agent asks of the harness that runs it: the worker, the model size and whose models. Each is optional, and
 * one that is set is a recommendation until the agent enforces it.
 */
import { type Agent, HarnessField, WorkerModelTier } from '@sdk';
import { Trans, useLingui } from '@lingui/react/macro';

import { providerLabel } from '@src/components/llm-sources/provider-label';
import { SettingsLine } from '@src/components/settings/settings-card';
import { useStatusRecord } from '@src/components/status/use-status-record';
import { SegmentedControl } from '@src/components/ui/segmented-control';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@src/components/ui/select';
import { WORKER_LABELS, WORKER_TYPES } from '@src/hooks/useWorkerHistory';

import type { AgentDocumentPatch } from './agent-fields';
import { AGENT_PROVIDERS, toDriverKey } from './agent-vocabularies';

/** The select's "nothing chosen" value: Radix reserves the empty string for "no selection". */
const UNSET = '__default';

enum Binding {
  Recommended = 'recommended',
  Enforced = 'enforced',
}

interface HarnessOption {
  value: string;
  label: string;
  /** Why it cannot be picked with the rest of what is set. */
  disabledWhy?: string;
}

export function AgentHarnessTab({
  profile,
  save,
  readOnly,
}: {
  profile: Pick<Partial<Agent>, 'worker_type' | 'model' | 'provider' | 'enforced'>;
  save: (patch: AgentDocumentPatch) => Promise<boolean>;
  readOnly: boolean;
}) {
  const { t } = useLingui();
  const { status } = useStatusRecord();
  /** The providers a worker can call; null when this computer does not say (nothing is held back then). */
  const callable = (worker: string) =>
    status?.harnesses.find((h) => h.worker_type === toDriverKey(worker))?.key_providers ?? null;
  const enforced = profile.enforced ?? [];
  const values: Record<HarnessField, string> = {
    [HarnessField.Worker]: toDriverKey(profile.worker_type),
    [HarnessField.Model]: profile.model ?? '',
    [HarnessField.Provider]: profile.provider ?? '',
  };
  const providers = values.worker_type ? callable(values.worker_type) : null;

  const commit = (patch: AgentDocumentPatch, next: HarnessField[]) =>
    void save({
      ...patch,
      enforced: next.length ? Object.values(HarnessField).filter((f) => next.includes(f)) : undefined,
    });
  const pick = (field: HarnessField, value: string) => {
    const patch: AgentDocumentPatch = { [field]: value || undefined };
    let kept = value ? enforced : enforced.filter((f) => f !== field);
    // A provider the newly picked worker cannot call could never run: it goes back to Default with the pick.
    const reach = field === HarnessField.Worker && value ? callable(value) : null;
    if (reach && values.provider && !reach.includes(values.provider)) {
      patch.provider = undefined;
      kept = kept.filter((f) => f !== HarnessField.Provider);
    }
    commit(patch, kept);
  };
  const bind = (field: HarnessField, binding: Binding) =>
    commit({}, binding === Binding.Enforced ? [...enforced, field] : enforced.filter((f) => f !== field));

  const rows: [HarnessField, string, HarnessOption[]][] = [
    [HarnessField.Worker, t`Worker type`, WORKER_TYPES.map((value) => ({ value, label: WORKER_LABELS[value] }))],
    [
      HarnessField.Model,
      t`Model size`,
      [
        { value: WorkerModelTier.SM, label: t`Small` },
        { value: WorkerModelTier.MD, label: t`Medium` },
        { value: WorkerModelTier.LG, label: t`Large` },
      ],
    ],
    [
      HarnessField.Provider,
      t`Model provider`,
      AGENT_PROVIDERS.map((value) => ({
        value,
        label: providerLabel(value),
        disabledWhy:
          providers && !providers.includes(value)
            ? t`${WORKER_LABELS[values.worker_type as keyof typeof WORKER_LABELS] ?? values.worker_type} cannot use it`
            : undefined,
      })),
    ],
  ];

  return (
    <div data-testid="agent-harness">
      <p className="mb-2 text-xs text-muted-foreground">
        <Trans>What this agent recommends, or enforces, for whoever runs it. All optional.</Trans>
      </p>
      <div className="flex flex-col divide-y rounded-md border">
        {rows.map(([field, label, options]) => {
          const value = values[field];
          const binding = enforced.includes(field) ? Binding.Enforced : Binding.Recommended;
          return (
            <SettingsLine
              key={field}
              testId={`agent-harness-${field}`}
              label={label}
              sub={
                value
                  ? binding === Binding.Enforced
                    ? t`Whoever runs it can’t change it`
                    : t`Whoever runs it can change it`
                  : undefined
              }
            >
              {value && (
                <SegmentedControl
                  ariaLabel={label}
                  testId={`agent-harness-${field}-binding`}
                  disabled={readOnly}
                  value={binding}
                  onChange={(next) => bind(field, next)}
                  options={[
                    [Binding.Recommended, t`Recommended`],
                    [Binding.Enforced, t`Enforced`],
                  ]}
                />
              )}
              <Select
                value={value || UNSET}
                disabled={readOnly}
                onValueChange={(next) => pick(field, next === UNSET ? '' : next)}
              >
                <SelectTrigger
                  aria-label={label}
                  className="h-8 w-auto min-w-[9rem] text-xs"
                  data-testid={`agent-harness-${field}-select`}
                >
                  <SelectValue />
                </SelectTrigger>
                <SelectContent align="end">
                  <SelectItem value={UNSET} className="text-xs">
                    <Trans>Default</Trans>
                  </SelectItem>
                  {options.map((o) => (
                    <SelectItem
                      key={o.value}
                      value={o.value}
                      disabled={!!o.disabledWhy}
                      className="text-xs"
                      data-testid={`agent-harness-${field}-${o.value}`}
                    >
                      {o.disabledWhy ? `${o.label} · ${o.disabledWhy}` : o.label}
                    </SelectItem>
                  ))}
                  {/* A value written by hand in agent.json (a model by name) is listed as itself, never rewritten. */}
                  {value && !options.some((o) => o.value === value) && (
                    <SelectItem value={value} className="text-xs">
                      {value}
                    </SelectItem>
                  )}
                </SelectContent>
              </Select>
            </SettingsLine>
          );
        })}
      </div>
    </div>
  );
}
