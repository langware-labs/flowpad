import { useState } from 'react';
import { Check } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import { badgeVariants } from '@src/components/ui/badge';
import { cn } from '@src/lib/utils';

// A label, not a control: the app's warning tone, as a pill.
const YELLOW = cn(
  badgeVariants({ variant: 'warning' }),
  'shrink-0 cursor-default whitespace-nowrap rounded-full font-medium',
);

/** A trusted contact's mark: the green check, wherever a person is listed. */
export function TrustedCheck({ className }: { className?: string }) {
  const { t } = useLingui();
  return (
    <Check
      className={cn('inline size-3.5 shrink-0 text-emerald-500', className)}
      strokeWidth={3}
      aria-label={t`Trusted`}
      data-testid="trusted-check"
    />
  );
}

/** "untrusted", a yellow chip: automations do not run on this person's messages. */
export function UntrustedBadge({ count, className }: { count?: number; className?: string }) {
  const { t } = useLingui();
  const [size, title, label] =
    count == null
      ? ['px-1.5 py-0 text-[10px]', t`Not trusted: automations are blocked`, <Trans>untrusted</Trans>]
      : [
          'px-2 py-0.5 text-xs',
          t`Automations are blocked: ${count} untrusted senders`,
          <Trans>{count} untrusted</Trans>,
        ];
  return (
    <span className={cn(YELLOW, size, className)} title={title} data-testid="untrusted-badge">
      {label}
    </span>
  );
}

/** The untrusted chip the user can act on: pointing at it (or tabbing to it) turns it into the green Trust,
 *  beside a red Block where the sender can be blocked. */
export function TrustChip({
  count,
  className,
  onTrust,
  onBlock,
}: {
  count?: number;
  className?: string;
  onTrust: () => Promise<void>;
  /** Given: the chip also offers Block. */
  onBlock?: () => Promise<void>;
}) {
  const { t } = useLingui();
  const [busy, setBusy] = useState(false);
  const run = (act: () => Promise<void>) => {
    setBusy(true);
    void act().finally(() => setBusy(false));
  };
  const button =
    'absolute inset-y-0 inline-flex items-center justify-center text-[10px] font-semibold text-white opacity-0 disabled:opacity-50 group-focus-within/untrusted:opacity-100 group-hover/untrusted:opacity-100';
  return (
    <span className={cn('group/untrusted relative inline-flex shrink-0', className)}>
      <UntrustedBadge
        count={count}
        className="group-focus-within/untrusted:invisible group-hover/untrusted:invisible"
      />
      <button
        type="button"
        className={cn(
          button,
          'start-0 bg-emerald-600 hover:bg-emerald-500',
          onBlock ? 'w-1/2 rounded-s' : 'w-full rounded',
        )}
        title={t`Automations run only on trusted contacts`}
        disabled={busy}
        data-testid="trust-button"
        onClick={() => run(onTrust)}
      >
        <Trans>Trust</Trans>
      </button>
      {onBlock && (
        <button
          type="button"
          className={cn(button, 'end-0 w-1/2 rounded-e bg-red-600 hover:bg-red-500')}
          title={t`Block this contact: their messages are not shown`}
          disabled={busy}
          data-testid="block-button"
          onClick={() => run(onBlock)}
        >
          <Trans>Block</Trans>
        </button>
      )}
    </span>
  );
}

/** "Automation blocked", the label over a held message's Run once / Run always. */
export function AutomationBlockedLabel() {
  return (
    <span className={cn(YELLOW, 'px-1.5 py-0 text-[10px]')} data-testid="automation-blocked">
      <Trans>Automation blocked</Trans>
    </span>
  );
}
