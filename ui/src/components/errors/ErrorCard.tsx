import { Trans, useLingui } from '@lingui/react/macro';
import { type DataSource, Trigger } from '@sdk';
import { AlertTriangle, CalendarDays, Check, Loader2 } from 'lucide-react';
import { ChannelBrowserLine } from '@src/components/data-sources/ChannelBrowserLine';
import { pullNow } from '@src/components/data-sources/source-pull';
import { useHelpRequestDiagnosis } from '@src/components/conversation/use-help-request-diagnosis';
import { SourceGlyph } from '@src/components/data-sources/SourceGlyph';
import { offerOf, useSourceSpecs } from '@src/components/data-sources/use-source-specs';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { cn } from '@src/lib/utils';
import { useDockNavigation } from '@src/navigation';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDiagnosisLinks } from '@src/notifications';
import { useErrorDetailsStore } from '@src/notifications/error-details-store';
import type { AppError, Fix, Waiting } from './app-error';
import { ErrorIcon } from './ErrorChip';
import { useErrors } from './ErrorsProvider';

const MAIN =
  'inline-flex h-7 items-center gap-1.5 rounded-md bg-primary px-3 text-xs font-medium text-primary-foreground hover:bg-primary/90 disabled:opacity-60';
const QUIET =
  'inline-flex h-7 items-center gap-1.5 rounded-md bg-muted px-3 text-xs font-medium text-muted-foreground hover:bg-muted/80 hover:text-foreground disabled:opacity-60';

/** THE card, one for every error wherever its chip was pressed: what happened, since when, what waits for it, the
 *  fix, Dismiss, Details. `onLeave`: what holds it closes, for something else is opened. */
export function ErrorCard({ error, onLeave }: { error: AppError; onLeave: () => void }) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const { busy, said, run, cancel, dismiss } = useErrors();
  const openDetails = useErrorDetailsStore((s) => s.open);
  const conversationId = useDiagnosisLinks((s) => s.links[error.key]);
  const doing = busy.get(error.key);
  const { account, why, since, waiting, fixes } = error;
  const go = (to: DockPointer) => () => {
    onLeave();
    navigation.openDock(to);
  };

  const button = (fix: Fix, main: boolean) => {
    // The one conversation about it is open already.
    const asked = fix.run.kind === 'diagnose' && !!conversationId;
    return (
      <button
        key={fix.label}
        type="button"
        className={main ? MAIN : QUIET}
        disabled={!!doing || asked}
        title={asked ? t`Already diagnosed — see the conversation` : undefined}
        onClick={() => void run(error, fix)}
        data-testid="error-fix"
        data-fix={fix.run.kind}
      >
        {doing?.label === fix.label && <Loader2 className="size-3.5 animate-spin" aria-hidden />}
        {(doing?.label === fix.label && fix.waits) || fix.label}
      </button>
    );
  };
  // The fix takes the person elsewhere (a sign-in window): the card says what it waits for, and can be told to stop.
  const away = doing?.waits ? doing : undefined;

  return (
    <div data-testid="error-card" data-error={error.key}>
      <div className="flex items-start gap-2.5">
        <div className={cn('rounded-md p-1.5', error.tone === 'red' ? 'bg-red-500/10' : 'bg-yellow-500/10')}>
          <ErrorIcon error={{ ...error, dismissed: false }} className="size-4" />
        </div>
        <div className="min-w-0 flex-1">
          <p className="text-sm font-medium" dir="auto">
            {error.title}
          </p>
          {(account || why || since) && (
            <p className="mt-0.5 line-clamp-4 break-words text-xs text-muted-foreground" data-testid="error-why">
              {account && (
                <button
                  type="button"
                  className="hover:text-foreground hover:underline"
                  onClick={go(DockPointer.forCredentials())}
                  data-testid="error-account"
                >
                  {account}
                </button>
              )}
              {[account && '', why, since].filter((part) => part !== undefined).join(' · ')}
            </p>
          )}
        </div>
      </div>
      {waiting.length > 0 && (
        <div className="mt-3 border-t border-border/60 pt-2">
          <p className="px-1.5 pb-1 text-[11px] font-medium text-muted-foreground">
            <Trans>Waiting for it</Trans>
          </p>
          {waiting.map((one) => (
            <button
              key={`${one.kind}-${one.id}`}
              type="button"
              className="flex h-7 w-full items-center gap-2 rounded px-1.5 text-start text-xs hover:bg-accent"
              onClick={go(
                one.kind === 'source'
                  ? DockPointer.forDataSources()
                  : one.kind === 'automation'
                    ? DockPointer.forAutomations()
                    : DockPointer.forCalendar(one.id),
              )}
              data-testid="error-waiting"
              data-kind={one.kind}
            >
              <WaitingIcon of={one} />
              <span className="truncate font-medium text-foreground" dir="auto">
                {one.name}
              </span>
              <span className="ms-auto shrink-0 text-muted-foreground">{one.note}</span>
            </button>
          ))}
        </div>
      )}
      {error.browser && <BrowserFix source={error.browser} />}
      {said[error.key] && !doing && (
        <p
          className="mt-3 rounded-md border border-red-500/60 bg-red-500/10 px-2 py-1 text-xs text-foreground"
          role="alert"
          data-testid="error-said"
        >
          {said[error.key]}
        </p>
      )}
      {conversationId && <DiagnosisStatusLine conversationId={conversationId} />}
      <div className="mt-3 flex flex-wrap items-center gap-2">
        {away ? (
          <>
            {button(away, true)}
            <button type="button" className={QUIET} onClick={cancel} data-testid="error-cancel">
              <Trans>Cancel</Trans>
            </button>
          </>
        ) : (
          <>
            {fixes.map((fix, i) => button(fix, i === 0))}
            {conversationId && (
              <button
                type="button"
                className={QUIET}
                onClick={go(DockPointer.forConversation(conversationId))}
                data-testid="error-open-conversation"
              >
                <Trans>Open conversation</Trans>
              </button>
            )}
            {error.dismiss && !error.dismissed && (
              <button type="button" className={QUIET} onClick={() => void dismiss(error)} data-testid="error-dismiss">
                <Trans>Dismiss</Trans>
              </button>
            )}
            <button
              type="button"
              className="ms-auto text-xs text-muted-foreground hover:text-foreground hover:underline"
              onClick={() => openDetails(error.details)}
              data-testid="error-details-open"
            >
              <Trans>Details</Trans>
            </button>
          </>
        )}
      </div>
    </div>
  );
}

/** The browser the source reads through, as its row in the channels list shows it: what is wrong and its button. */
function BrowserFix({ source }: { source: DataSource }) {
  const offer = offerOf(useSourceSpecs().specFor(source.provider), (source.config ?? {}) as Record<string, string>);
  return (
    <div className="mt-3 border-t border-border/60 pt-2 [&>*]:px-1.5 [&>*]:pb-0">
      <ChannelBrowserLine
        source={source}
        channel={offer?.title || source.name || source.provider}
        signInUrl={offer?.sign_in_url ?? ''}
        onChanged={() => void pullNow(source)}
      />
    </div>
  );
}

function WaitingIcon({ of: { kind, source } }: { of: Waiting }) {
  const { specFor } = useSourceSpecs();
  if (source) return <SourceGlyph source={source} spec={specFor(source.provider)} className="size-3.5 shrink-0" />;
  const Icon = kind === 'answer' ? CalendarDays : iconForType(Trigger.type);
  return <Icon className="size-3.5 shrink-0 text-muted-foreground" aria-hidden />;
}

/** The diagnosis started from an error, as one line — the same conversation, seen from the error. It reads the
 *  conversation's own state (``help-request-diagnosis``); while the diagnosis runs it looks again now and then,
 *  like the request line in the conversation does. */
function DiagnosisStatusLine({ conversationId }: { conversationId: string }) {
  const { t } = useLingui();
  const state = useHelpRequestDiagnosis(conversationId);

  const d = state?.diagnosis;
  let status: 'diagnosing' | 'replied' | 'reported' | 'fixed' | 'report' | 'diagnosed' | 'failed';
  let text: string;
  if (!state || state.state === 'diagnosing' || state.state === 'fixing') {
    status = 'diagnosing';
    text = t`Diagnosing… you'll get a message when it's done`;
  } else if (state.reported && state.replied) {
    status = 'replied';
    text = t`Help desk replied`;
  } else if (state.reported) {
    status = 'reported';
    text = t`Sent to the help desk`;
  } else if (!d) {
    status = 'failed';
    text = t`The diagnosis could not run — you can report it from the conversation`;
  } else if (d.status === 'fixed') {
    status = 'fixed';
    text = t`Fixed: ${d.fix || d.summary}`;
  } else if (state.reportable) {
    status = 'report';
    text = t`Couldn't fix it here — report it from the conversation`;
  } else {
    status = 'diagnosed';
    text = t`Diagnosed: ${d.summary}`;
  }
  return (
    <p
      className="mt-3 flex items-start gap-1.5 rounded-md bg-muted/60 px-2 py-1 text-xs text-foreground/90"
      data-testid="error-diagnosis-status"
      data-status={status}
    >
      {status === 'diagnosing' ? (
        <Loader2 className="mt-0.5 h-3 w-3 shrink-0 animate-spin" aria-hidden />
      ) : status === 'failed' || status === 'report' ? (
        <AlertTriangle className="mt-0.5 h-3 w-3 shrink-0 text-amber-500" aria-hidden />
      ) : (
        <Check className="mt-0.5 h-3 w-3 shrink-0 text-green-500" aria-hidden />
      )}
      <span className="min-w-0">{text}</span>
    </p>
  );
}
