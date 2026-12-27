import React from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { Loader2, LogIn } from 'lucide-react';
import { Button } from '@src/components/ui/button';
import { useProviderSignIn } from '@src/components/oauth/use-provider-sign-in';

export interface ConnectButtonProps {
  /** The provider to sign in to (`google`, `github`). */
  provider: string;
  /** Its scope group (`gmail`), each its own sign-in; none — the provider's default. */
  group?: string;
  /** The data source this sign-in is for: the backend asks for its group and scopes. */
  source?: string;
  /** What the grant must cover, when there is no `source` to read it from. */
  scopes?: string[];
  onGranted: () => void;
  /** Denied, cancelled or failed after it started. Left out, `onError` is told: it never ends in silence. */
  onNotFinished?: () => void;
  /** It could not start. */
  onError: (e: unknown) => void;
  /** Also take a grant of the same group made elsewhere while this one waits. */
  listen?: boolean;
  disabled?: boolean;
  label?: React.ReactNode;
  icon?: React.ReactNode;
  size?: 'sm' | 'default';
  variant?: 'default' | 'outline' | 'ghost';
  className?: string;
  testId?: string;
}

/**
 * THE Connect button: every screen that signs a person in to a provider renders this (directly or through a
 * provider's own wrapper, `ConnectGithubButton`), never its own copy of start + pending + completion.
 */
export function ConnectButton({
  provider,
  group,
  source,
  scopes,
  onGranted,
  onNotFinished,
  onError,
  listen,
  disabled,
  label,
  icon,
  size,
  variant,
  className,
  testId = 'connect-button',
}: ConnectButtonProps): React.ReactElement {
  const { t } = useLingui();
  const { connecting, signIn } = useProviderSignIn(provider, {
    group,
    source,
    scopes,
    onGranted,
    onNotFinished: onNotFinished ?? (() => onError(new Error(t`The sign-in did not finish.`))),
    onError,
    listen,
  });
  return (
    <Button
      type="button"
      size={size}
      variant={variant}
      className={className}
      disabled={disabled || connecting}
      aria-busy={connecting}
      onClick={() => void (connecting || signIn())}
      data-testid={testId}
    >
      {connecting ? (
        <Loader2 className="me-1.5 h-3 w-3 animate-spin" />
      ) : (
        (icon ?? <LogIn className="me-1.5 h-3 w-3" />)
      )}
      {label ?? <Trans>Connect</Trans>}
    </Button>
  );
}

export default ConnectButton;
