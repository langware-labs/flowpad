import { initialsFromLabel } from './participant-display';
import { useState, type ReactNode } from 'react';
import { Check, Loader2 } from 'lucide-react';
import type { IContactProfile, ISenderCandidate } from '@sdk';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { Tooltip, TooltipContent, TooltipTrigger } from '@src/components/ui/tooltip';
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

/** As many people as the tooltip names; the rest are counted. */
const MAX_NAMED = 10;

/** Who an untrusted chip is about, while the pointer (or the focus) is on it: each one's name and address, read
 *  then. Above the chip, so what it offers stays in reach; gone with the pointer, so the row under it is too. */
function WhoTooltip({ who, children }: { who: () => Promise<IContactProfile[]>; children: ReactNode }) {
  const [people, setPeople] = useState<IContactProfile[]>([]);
  const extraCount = people.length - MAX_NAMED;
  return (
    <Tooltip
      delayDuration={0}
      disableHoverableContent
      onOpenChange={(open) => {
        if (open) void who().then(setPeople, () => setPeople([]));
      }}
    >
      <TooltipTrigger asChild>{children}</TooltipTrigger>
      {people.length > 0 && (
        <TooltipContent className="max-w-96" data-testid="untrusted-who">
          {people.slice(0, MAX_NAMED).map(({ channel, address, name }) => (
            <div key={`${channel}:${address}:${name}`} className="truncate">
              <span className="font-medium">{name || address}</span>
              {name && address !== name && <span className="text-muted-foreground"> {address}</span>}
            </div>
          ))}
          {extraCount > 0 && (
            <div className="text-muted-foreground">
              <Trans>+{extraCount} more</Trans>
            </div>
          )}
        </TooltipContent>
      )}
    </Tooltip>
  );
}

/** The untrusted chip the user can act on: pointing at it (or tabbing to it) turns it into the green Trust,
 *  beside a red Block where the sender can be blocked. */
export function TrustChip({
  count,
  className,
  onTrust,
  onBlock,
  who,
}: {
  count?: number;
  className?: string;
  onTrust: () => Promise<void>;
  /** Given: the chip also offers Block. */
  onBlock?: () => Promise<void>;
  /** Given: pointing at the chip says who it is about. For a chip that stands for people not named beside it. */
  who?: () => Promise<IContactProfile[]>;
}) {
  const { t } = useLingui();
  const [busy, setBusy] = useState(false);
  const run = (act: () => Promise<void>) => {
    setBusy(true);
    void act().finally(() => setBusy(false));
  };
  const button =
    'absolute inset-y-0 inline-flex items-center justify-center text-[10px] font-semibold text-white opacity-0 disabled:opacity-50 group-focus-within/untrusted:opacity-100 group-hover/untrusted:opacity-100';
  const chip = (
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
  return who ? <WhoTooltip who={who}>{chip}</WhoTooltip> : chip;
}

/** "Automation blocked", the label over a held message's Run once / Run always. */
export function AutomationBlockedLabel() {
  return (
    <span className={cn(YELLOW, 'px-1.5 py-0 text-[10px]')} data-testid="automation-blocked">
      <Trans>Automation blocked</Trans>
    </span>
  );
}

/** The matcher at work on a sender: a small spinner beside their name. */
export function MatchingMark() {
  const { t } = useLingui();
  const label = t`Analyzing contact`;
  return (
    <span className="inline-flex shrink-0" title={label} data-testid="match-running">
      <Loader2 className="size-3.5 animate-spin text-muted-foreground" aria-label={label} />
    </span>
  );
}

/** A pending match: the amber "?" on the sender's name. It opens the question — the Flowpad user they may be,
 *  with Match and Not them. Why the matcher thinks so is the candidate's tooltip. */
export function MatchQuestion({
  candidate,
  onAnswer,
}: {
  candidate: ISenderCandidate;
  onAnswer: (accept: boolean) => Promise<void>;
}) {
  const { t } = useLingui();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const answer = (accept: boolean) => {
    setBusy(true);
    void onAnswer(accept).finally(() => {
      setBusy(false);
      setOpen(false);
    });
  };
  const initials = initialsFromLabel(candidate.display_name);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <button
          type="button"
          className="inline-flex size-[15px] shrink-0 items-center justify-center rounded-full border-[1.5px] border-amber-500 text-[10px] font-bold leading-none text-amber-500"
          title={t`Same person as a contact? Click to choose`}
          data-testid="match-pending"
        >
          ?
        </button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-72 p-2.5 text-xs" data-testid="match-popover">
        <div className="mb-2 text-muted-foreground">
          <Trans>Same person as</Trans>
        </div>
        <div className="flex items-center gap-2" title={candidate.reasons.join(' · ')}>
          <span className="inline-flex size-6 shrink-0 items-center justify-center rounded-full bg-primary text-[10px] font-bold text-primary-foreground">
            {initials}
          </span>
          <div className="min-w-0">
            <div className="truncate font-semibold text-foreground">{candidate.display_name}</div>
            <div className="truncate text-[11px] text-muted-foreground">{candidate.email}</div>
          </div>
          <button
            type="button"
            className="ms-auto rounded bg-emerald-600 px-2 py-0.5 text-[11px] font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
            disabled={busy}
            data-testid="match-button"
            onClick={() => answer(true)}
          >
            <Trans>Match</Trans>
          </button>
        </div>
        <div className="mt-2 flex justify-end border-t border-border/50 pt-1.5">
          <button
            type="button"
            className="text-[11px] text-muted-foreground hover:text-foreground disabled:opacity-50"
            title={t`They are not: never suggested again`}
            disabled={busy}
            data-testid="match-not-him"
            onClick={() => answer(false)}
          >
            <Trans>Not them</Trans>
          </button>
        </div>
      </PopoverContent>
    </Popover>
  );
}
