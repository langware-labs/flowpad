import { useState } from 'react';
import { Check } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import { cn } from '@src/lib/utils';

const YELLOW = 'inline-flex shrink-0 items-center whitespace-nowrap rounded bg-yellow-400 font-bold text-black';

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

/** "untrusted", yellow on black: automations do not run on this person's messages. */
export function UntrustedBadge({ count, className }: { count?: number; className?: string }) {
  const { t } = useLingui();
  return (
    <span
      className={cn(YELLOW, count == null ? 'px-1 text-[10px]' : 'px-1.5 py-0.5 text-xs', className)}
      title={
        count == null ? t`Not trusted: automations are blocked` : t`Automations are blocked: ${count} untrusted senders`
      }
      data-testid="untrusted-badge"
    >
      {count == null ? <Trans>untrusted</Trans> : <Trans>{count} untrusted</Trans>}
    </span>
  );
}

/** "Automation blocked", the label over a held message's Run once / Run always. */
export function AutomationBlockedLabel() {
  return (
    <span className={cn(YELLOW, 'px-1 text-[10px]')} data-testid="automation-blocked">
      <Trans>Automation blocked</Trans>
    </span>
  );
}

/** The inline "Trust" beside an untrusted person. */
export function TrustButton({ onTrust }: { onTrust: () => Promise<void> }) {
  const { t } = useLingui();
  const [busy, setBusy] = useState(false);
  return (
    <button
      type="button"
      className="inline-flex shrink-0 items-center rounded border px-1.5 text-[10px] hover:bg-accent disabled:opacity-50"
      title={t`Automations run only on trusted contacts`}
      disabled={busy}
      data-testid="trust-button"
      onClick={() => {
        setBusy(true);
        void onTrust().finally(() => setBusy(false));
      }}
    >
      <Trans>Trust</Trans>
    </button>
  );
}
