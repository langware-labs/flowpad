import { useMemo, useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import { Button } from '@src/components/ui/button';
import { Input } from '@src/components/ui/input';
import { COMPACT, localInput, reminderChoices, TimeChoices } from './NeedsYouRemind';

/** "Later" on an item: the times to come back at, one press each, or a time of one's own. */
export function LaterChoices({ busy, onPick }: { busy: boolean; onPick: (at: Date) => void }) {
  const { t } = useLingui();
  const choices = useMemo(() => reminderChoices(new Date()), []);
  const [own, setOwn] = useState<string | null>(null);
  const at = own ? new Date(own) : null;
  return (
    <>
      <TimeChoices choices={choices} busy={busy} onPick={onPick} testId="later-choice" />
      {own === null ? (
        <Button
          variant="outline"
          size="sm"
          className={COMPACT}
          disabled={busy}
          onClick={() => setOwn(localInput(choices[2].at))}
          data-testid="later-pick"
        >
          {t`Pick a time…`}
        </Button>
      ) : (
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
          <Button
            type="submit"
            size="sm"
            className={COMPACT}
            disabled={busy || !at || at <= new Date()}
            data-testid="later-pick-set"
          >
            {t`Set`}
          </Button>
        </form>
      )}
    </>
  );
}
