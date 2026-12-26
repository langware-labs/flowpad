import { useLingui } from '@lingui/react/macro';
import type { TagStatus } from '@sdk/entities/tag';
import { basisWords } from '@src/components/ui/basis-badge';

/** Who stands behind a tag, drawn and worded as on a statement. With `onChange` it is a dropdown that changes it. */
export function TagStatusBadge({
  status,
  onChange,
}: {
  status: TagStatus | null | undefined;
  onChange?: (status: TagStatus) => void;
}) {
  const { t } = useLingui();
  if (!status) return null;
  const words = basisWords();
  // `agreed` is between people: it is not changed here.
  if (!onChange || status === 'agreed') {
    return (
      <span className="basis-badge" data-basis={status}>
        {words[status]}
      </span>
    );
  }
  return (
    <select
      className="basis-badge"
      data-basis={status}
      data-testid="tag-status"
      aria-label={t`Change state`}
      title={t`Change state`}
      value={status}
      onChange={(e) => onChange(e.target.value as TagStatus)}
    >
      <option value="stated">{words.stated}</option>
      <option value="proposed">{words.proposed}</option>
    </select>
  );
}
