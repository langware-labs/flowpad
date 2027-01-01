import { useMemo, useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import { Input } from '@src/components/ui/input';
import { localInput, reminderChoices, TimeChoices } from './NeedsYouRemind';
import { ToneButton } from './ToneButton';

/** "Later" on an item: the times to come back at, one press each, or instead of them a time of one's own. None is
 *  after `before`, when it would not come back. */
export function LaterChoices({
  busy,
  before,
  onPick,
}: {
  busy: boolean;
  before?: Date;
  onPick: (at: Date) => void;
}) {
  const { t } = useLingui();
  const choices = useMemo(() => reminderChoices(new Date()).filter(({ at }) => !before || at < before), [before]);
  const [own, setOwn] = useState<string | null>(null);
  const at = own ? new Date(own) : null;
  if (own === null) {
    return (
      <>
        <TimeChoices choices={choices} busy={busy} onPick={onPick} testId="later-choice" />
        <ToneButton
          tone="plain"
          disabled={busy}
          onClick={() => setOwn(localInput((choices[2] ?? choices.at(-1))?.at ?? new Date()))}
          data-testid="later-pick"
        >
          {t`Pick a time…`}
        </ToneButton>
      </>
    );
  }
  return (
    <form
      className="flex items-center gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        if (at) onPick(at);
      }}
    >
      <Input
        autoFocus
        type="datetime-local"
        className="h-6 w-auto px-2 text-xs md:text-xs"
        value={own}
        onChange={(e) => setOwn(e.target.value)}
        data-testid="later-pick-input"
      />
      <ToneButton tone="action" type="submit" disabled={busy || !at || at <= new Date() || (!!before && at >= before)} data-testid="later-pick-set">
        {t`Set`}
      </ToneButton>
    </form>
  );
}
