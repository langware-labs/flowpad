import { WorkerModelTier } from '@sdk';
import { useLingui } from '@lingui/react/macro';

import { SettingsLine } from '@src/components/settings/settings-card';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@src/components/ui/select';

/** The select's "nothing chosen" value: Radix reserves the empty string for "no selection". */
const DEFAULT_SIZE = '__default';

/** The model sizes by the words people choose them by, and the word of any one value. */
export function useModelSizes() {
  const { t } = useLingui();
  const sizes = [
    { value: WorkerModelTier.SM, label: t`Fast` },
    { value: WorkerModelTier.MD, label: t`Balanced` },
    { value: WorkerModelTier.LG, label: t`Accurate` },
  ];
  /** A model named by hand is its own word. */
  const labelOf = (value: string) => sizes.find((size) => String(size.value) === value)?.label ?? value;
  return { sizes, labelOf };
}

/**
 * Which model size the agent needs. Unset means "work with whatever the person's budget gives" — the
 * agent never conflicts. A size makes the agent ask for it: a budget that does not offer that size is
 * refused in words when the agent starts, rather than silently answered by a different model.
 *
 * A value that is not one of the three sizes (a model named by hand in `agent.json`) stays
 * representable: it is listed as itself instead of being rewritten on the next save.
 */
export function AgentModelSizeField({
  value,
  onCommit,
}: {
  value?: string | null;
  onCommit: (value: string | undefined) => void;
}) {
  const { t } = useLingui();
  const { sizes } = useModelSizes();
  const current = value || DEFAULT_SIZE;
  const isCustom = current !== DEFAULT_SIZE && !sizes.some((size) => String(size.value) === current);

  return (
    <SettingsLine
      label={t`Size`}
      help={t`Whatever I get: works with any model your budget gives. A size: the agent does not start without it.`}
      testId="agent-model-size"
    >
      <Select value={current} onValueChange={(next) => onCommit(next === DEFAULT_SIZE ? undefined : next)}>
        <SelectTrigger aria-label={t`Model size`} className="h-8 w-auto min-w-[9rem] text-xs">
          <SelectValue />
        </SelectTrigger>
        <SelectContent align="end">
          <SelectItem value={DEFAULT_SIZE} data-testid="agent-model-size-default">
            {t`Whatever I get`}
          </SelectItem>
          {sizes.map((size) => (
            <SelectItem key={size.value} value={size.value} data-testid={`agent-model-size-${size.value}`}>
              {size.label}
            </SelectItem>
          ))}
          {isCustom ? <SelectItem value={current}>{current}</SelectItem> : null}
        </SelectContent>
      </Select>
    </SettingsLine>
  );
}
