import { dataContext, dataManager, OAuthEventType, type OAuthConsentNoticePayload } from '@sdk';
import { Trans } from '@lingui/react/macro';
import { useEffect, useRef, useState } from 'react';
import { Button } from '@src/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@src/components/ui/dialog';
import { providerIcon } from './provider-icon';

/**
 * Said right before a provider's own page opens: what Flowpad reads there, what it does with it, where it goes.
 * Mounted once: the sign-in service asks here whichever screen the sign-in started on, so none can leave it out.
 */
export function SignInNoticeModal() {
  const [ask, setAsk] = useState<OAuthConsentNoticePayload | null>(null);
  const open = useRef<OAuthConsentNoticePayload | null>(null);
  const show = (next: OAuthConsentNoticePayload | null, goOn = false) => {
    open.current?.answer(goOn);
    open.current = next;
    setAsk(next);
  };
  useEffect(() => {
    const onNotice = (next: OAuthConsentNoticePayload) => show(next);
    dataManager.on(OAuthEventType.CONSENT_NOTICE, onNotice);
    return () => {
      dataManager.off(OAuthEventType.CONSENT_NOTICE, onNotice);
    };
  }, []);
  if (!ask) return null;
  const Mark = providerIcon({ name: ask.provider });
  return (
    <Dialog open onOpenChange={(next) => !next && show(null)}>
      {/* Above the question window (AskModal, z-60) a sign-in can start from: under it, its button cannot be pressed. */}
      <DialogContent className="z-[70] max-w-md" overlayClassName="z-[70]" data-testid="sign-in-notice">
        <DialogHeader>
          <DialogTitle>
            <Trans>Connect {ask.title}</Trans>
          </DialogTitle>
          <DialogDescription>{ask.notice}</DialogDescription>
        </DialogHeader>
        <p className="text-sm text-muted-foreground">
          {/* True only on the person's own computer: a cloud machine keeps it too, but not here. */}
          {dataContext.caps.osDialogs && (
            <>
              <Trans>By default this stays on your computer.</Trans>{' '}
            </>
          )}
          <Trans>
            When an agent works on it, it goes to the AI model you chose. Flowpad never uses it to train AI models.
          </Trans>{' '}
          <a
            href="https://flowpad.ai/privacy"
            target="_blank"
            rel="noopener noreferrer"
            className="underline hover:text-foreground"
          >
            <Trans>Privacy policy</Trans>
          </a>
        </p>
        <DialogFooter>
          <Button variant="ghost" onClick={() => show(null)}>
            <Trans>Cancel</Trans>
          </Button>
          <Button
            variant="outline"
            className="gap-2.5"
            onClick={() => show(null, true)}
            data-testid="sign-in-notice-go"
          >
            <Mark className="size-4" />
            <Trans>Sign in with {ask.providerTitle}</Trans>
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
