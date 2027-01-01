import { WorkerModelTier } from '@sdk';
import { useLingui } from '@lingui/react/macro';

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
