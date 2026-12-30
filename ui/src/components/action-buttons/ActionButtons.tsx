import { useEffect, useState, type CSSProperties } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { ACTION_TONES, type ActionButton } from '@sdk/models/ChannelSpec';
import { ConfirmDialog } from '@src/components/ui/confirm-dialog';
import { Button } from '@src/components/ui/button';
import { InputDialog } from '@src/components/ui/input-dialog';
import { errorMessage } from '@src/lib/error-message';
import { lucideByName } from '@src/lib/lucide-by-name';
import { cn } from '@src/lib/utils';
import { formatTimeAgo } from '@src/utils/format-time-ago';

/** The colour of a toned button is its tint and its edge; its words stay the foreground colour. */
const TONED =
  'border-[hsl(var(--tone)/0.5)] bg-[hsl(var(--tone)/0.14)] text-foreground hover:bg-[hsl(var(--tone)/0.26)] hover:text-foreground';
function toned({ tone, destructive }: ActionButton) {
  const says = ACTION_TONES.find((one) => one === tone) ?? (destructive ? 'bad' : null);
  return says && { 'data-tone': says, style: { '--tone': `var(--tone-${says})` } as CSSProperties };
}

/**
 * Buttons that are data (`ActionSpec`), wherever they are drawn and whoever says them. Each asks what it declares
 * (a question, a sentence) before it runs, one runs at a time, and a refusal shows its own words in place.
 */
export function ActionButtons<A extends ActionButton>({
  actions,
  run,
  failure: said = null,
  onHeld,
  testId = 'conversation-action',
  className,
}: {
  actions: readonly A[];
  run: (action: A, words: string) => Promise<void>;
  /** A failure that came later than the press. */
  failure?: string | null;
  /** The person is in the middle of one: it runs, or it asks them something. */
  onHeld?: (held: boolean) => void;
  testId?: string;
  className?: string;
}) {
  const { t } = useLingui();
  const [busy, setBusy] = useState<string | null>(null);
  const [refused, setFailure] = useState<string | null>(null);
  const [pending, setPending] = useState<{ action: A; mode: 'confirm' | 'text' } | null>(null);
  const failure = refused ?? said;
  const held = busy !== null || pending !== null;
  useEffect(() => {
    onHeld?.(held);
    return () => onHeld?.(false);
  }, [held, onHeld]);

  const start = async (action: A, words = '') => {
    setBusy(action.id);
    setFailure(null);
    try {
      await run(action, words);
    } catch (err) {
      setFailure(errorMessage(err, t`${action.label} failed`));
    } finally {
      setBusy(null);
    }
  };

  const ask = (action: A) => {
    if (action.needs_text) setPending({ action, mode: 'text' });
    else if (action.confirm) setPending({ action, mode: 'confirm' });
    else void start(action);
  };
  const close = (open: boolean) => !open && setPending(null);

  return (
    <div className={cn('flex w-full flex-col gap-1', className)}>
      <div className="flex flex-wrap items-center gap-1">
        {actions.map((action) => {
          const { done } = action;
          if (done) {
            const when = formatTimeAgo(done.at ?? '') ?? '';
            const { label } = done;
            return (
              <span
                key={action.id}
                aria-disabled="true"
                data-testid={`${testId}-done-${action.id}`}
                className="inline-flex h-6 items-center gap-1 rounded-md border border-border bg-muted/50 px-2 text-[11px] text-muted-foreground"
              >
                {when ? (
                  <Trans>
                    ✓ {label} · {when}
                  </Trans>
                ) : (
                  <>✓ {label}</>
                )}
              </span>
            );
          }
          const Icon = action.icon_name ? lucideByName(action.icon_name) : null;
          const colour = toned(action);
          return (
            <Button
              key={action.id}
              variant="outline"
              size="sm"
              onClick={() => ask(action)}
              disabled={busy !== null}
              data-testid={`${testId}-${action.id}`}
              {...colour}
              className={cn('h-6 gap-1 px-2 text-[11px]', colour && TONED)}
            >
              {Icon && <Icon className="h-3 w-3" />}
              {busy === action.id ? <Trans>Working…</Trans> : action.label}
            </Button>
          );
        })}
      </div>
      {failure && (
        // Tinted with a red border; the words stay the foreground colour.
        <p
          role="alert"
          data-testid={`${testId}-error`}
          className="w-full rounded border border-red-500/60 bg-red-500/10 px-2 py-1 text-xs"
        >
          {failure}
        </p>
      )}
      <ConfirmDialog
        open={pending?.mode === 'confirm'}
        onOpenChange={close}
        title={pending?.action.label ?? ''}
        description={pending?.action.confirm ?? ''}
        confirmLabel={pending?.action.label ?? t`Confirm`}
        cancelLabel={t`Cancel`}
        variant={pending?.action.destructive ? 'destructive' : 'default'}
        onConfirm={() => pending && void start(pending.action)}
        testId={`${testId}-confirm`}
      />
      <InputDialog
        open={pending?.mode === 'text'}
        onOpenChange={close}
        title={pending?.action.label ?? ''}
        placeholder={t`Why?`}
        confirmLabel={t`Send`}
        cancelLabel={t`Cancel`}
        onConfirm={(words) => pending && void start(pending.action, words)}
        multiline
        testId={`${testId}-text`}
      />
    </div>
  );
}
