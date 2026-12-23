/**
 * "Automate messages like this", on a message: the Vibe icon beside its tags opens a card where the person says
 * what should happen with messages like it; a background session builds that automation (the auto-stream-inbox skill).
 * The message shows how it goes, and the chip opens the session in Vibe.
 */
import { useState, type KeyboardEvent } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { CircleAlert, Loader2 } from 'lucide-react';
import type { AgenticProcess } from '@sdk';
import { useMessagePanel } from '@src/components/tags/use-message-panel';
import { Button } from '@src/components/ui/button';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { Textarea } from '@src/components/ui/textarea';
import { MODE_ICONS } from '@src/components/view-mode/mode-vocabulary';
import { automateState } from '@src/hooks/conversation/useMessageAutomationSessions';
import { errorMessage } from '@src/lib/error-message';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { CHIP_LAYOUT } from './EntityChip';

const VibeIcon = MODE_ICONS.vibe;

/** The card: what should happen with messages like this. `onAutomate` starts the session; the card stays open,
 *  text kept, when it fails. */
export function AutomateCard({
  onAutomate,
  onClose,
  onStarted = onClose,
}: {
  onAutomate: (request: string) => Promise<unknown>;
  onClose: () => void;
  onStarted?: () => void;
}) {
  const { t } = useLingui();
  const [request, setRequest] = useState('');
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async () => {
    if (!request.trim() || starting) return;
    setStarting(true);
    setError(null);
    try {
      await onAutomate(request.trim());
      onStarted();
    } catch (e) {
      setError(errorMessage(e, t`Could not start the session`));
    } finally {
      setStarting(false);
    }
  };
  const onKeyDown = (e: KeyboardEvent) => {
    if (e.key !== 'Enter' || e.shiftKey || e.nativeEvent.isComposing) return;
    e.preventDefault();
    void submit();
  };

  return (
    <>
      <h3 className="mb-2 flex items-center gap-1.5 text-sm font-medium">
        <VibeIcon className="size-3.5 text-violet-500" />
        <Trans>Automate messages like this</Trans>
      </h3>
      <Textarea
        autoFocus
        rows={3}
        value={request}
        onChange={(e) => setRequest(e.target.value)}
        onKeyDown={onKeyDown}
        aria-label={t`What should happen with messages like this?`}
        placeholder={t`What should happen with messages like this?`}
        data-testid="message-automate-request"
      />
      {error && (
        <p
          role="alert"
          className="mt-2 rounded border border-destructive bg-destructive/10 px-2 py-1 text-xs text-foreground"
        >
          {error}
        </p>
      )}
      <div className="mt-2 flex justify-end gap-2">
        <Button size="sm" variant="ghost" onClick={onClose}>
          <Trans>Cancel</Trans>
        </Button>
        <Button
          size="sm"
          disabled={!request.trim() || starting}
          onClick={() => void submit()}
          data-testid="message-automate-submit"
        >
          {starting && <Loader2 className="size-3.5 animate-spin" />}
          <Trans>Automate</Trans>
        </Button>
      </div>
    </>
  );
}

/** The icon beside a message's tags in its conversation, and its card. */
export function AutomateMessageButton({
  messageId,
  onAutomate,
}: {
  messageId: string;
  onAutomate: (request: string) => Promise<unknown>;
}) {
  const { t } = useLingui();
  const { isOpen, setOpen } = useMessagePanel(messageId);
  return (
    <Popover open={isOpen('automate')} onOpenChange={(open) => setOpen('automate', open)}>
      <PopoverTrigger asChild>
        <button
          type="button"
          data-testid="message-automate-button"
          aria-label={t`Automate messages like this`}
          title={t`Automate messages like this`}
          className="shrink-0 self-center rounded p-0.5 text-violet-500 hover:bg-violet-500/15"
        >
          <VibeIcon className="size-3.5" />
        </button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-96 p-3" data-testid="message-automate-card">
        <AutomateCard onAutomate={onAutomate} onClose={() => setOpen('automate', false)} />
      </PopoverContent>
    </Popover>
  );
}

/** How the session that automates messages like this one stands; a click opens it in Vibe. */
export function AutomateSessionChip({ session }: { session: AgenticProcess }) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const state = automateState(session);
  const label = {
    working: t`Automating…`,
    ready: t`Automation ready`,
    needs_you: t`Automation needs you`,
    failed: t`Automation failed`,
  }[state];
  const Icon = state === 'working' ? Loader2 : state === 'failed' ? CircleAlert : VibeIcon;
  return (
    <button
      type="button"
      onClick={() => navigation.openDock(DockPointer.forVibeSession(session.id))}
      title={t`Open the session in Vibe`}
      data-testid="message-automate-chip"
      data-status={state}
      className={`${CHIP_LAYOUT} border text-foreground ${
        state === 'failed' ? 'border-destructive/60 bg-destructive/10' : 'border-violet-500/40 bg-violet-500/10'
      }`}
    >
      <Icon className={`h-3 w-3 shrink-0 ${state === 'working' ? 'animate-spin' : ''}`} />
      <span className="truncate">{label}</span>
    </button>
  );
}
