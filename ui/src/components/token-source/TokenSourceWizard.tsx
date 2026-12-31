/**
 * "What should Claude run on?" — two steps: the kind of source, then that source. The look and the crumbs of
 * the Make an agent wizard. Nothing is switched before the last button, and a choice lasts until Flowpad
 * restarts, for the project it was made in.
 */
import { lmKeysService, LMApiProvider, LoginState, oauthService, OAUTH_PROVIDERS, TypeId } from '@sdk';
import { Trans, useLingui } from '@lingui/react/macro';
import { Cloud, KeyRound, Loader2 } from 'lucide-react';
import { type ReactNode, useEffect, useRef, useState } from 'react';

import { useHarnessSignIn } from '@src/components/harness-login/HarnessSignInDialog';
import { labelForWorker, workerOf } from '@src/components/llm-sources/use-llm-sources';
import { Button } from '@src/components/ui/button';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@src/components/ui/dialog';
import { Input } from '@src/components/ui/input';
import { errorMessage } from '@src/lib/error-message';
import { cn } from '@src/lib/utils';
import { providerMetaFor } from '@src/tabs/provider-meta';

import { closeWizard, type SourceAsk, type WizardStep } from './token-source-store';
import { useChoose, useTokenSources } from './use-token-sources';

const PROVIDER_NAME: Record<string, string> = {
  [LMApiProvider.Anthropic]: 'Anthropic',
  [LMApiProvider.OpenRouter]: 'OpenRouter',
  [LMApiProvider.OpenAI]: 'OpenAI',
  [LMApiProvider.Vertex]: 'Google Vertex',
};
export const providerName = (provider: string) => PROVIDER_NAME[provider] ?? provider;

interface StepProps {
  ask: SourceAsk;
  h: string;
  onBack: () => void;
}

export function TokenSourceWizard({ ask }: { ask: SourceAsk & { step?: WizardStep } }) {
  const { t } = useLingui();
  const [step, setStep] = useState<WizardStep>(ask.step ?? 'pick');
  const h = labelForWorker(workerOf(ask.kind));
  const words: Record<Exclude<WizardStep, 'pick'>, { done: string; crumb: string; title: string }> = {
    signin: { done: t`${h} login`, crumb: t`Sign in`, title: t`Sign in to ${h}` },
    key: { done: t`API key`, crumb: t`Set the key`, title: t`Which key should ${h} use?` },
    budget: { done: t`Flowpad tokens`, crumb: t`Select budget`, title: t`Which budget should ${h} use?` },
  };
  const at = step === 'pick' ? null : words[step];
  const props = { ask, h, onBack: () => setStep('pick') };
  return (
    <Dialog open onOpenChange={(next) => !next && closeWizard()}>
      <DialogContent
        className="max-h-[85vh] overflow-y-auto sm:max-w-3xl"
        data-testid="token-source-wizard"
        // The step takes the focus, not the way back above it.
        onOpenAutoFocus={(event) => {
          event.preventDefault();
          (event.currentTarget as HTMLElement).querySelector<HTMLElement>('h2 ~ * :is(button, input)')?.focus();
        }}
      >
        <DialogHeader className="sr-only">
          <DialogTitle>
            <Trans>Token source</Trans>
          </DialogTitle>
          <DialogDescription>
            <Trans>Choose what {h} runs on.</Trans>
          </DialogDescription>
        </DialogHeader>
        <section className="w-full rounded-xl border bg-card p-5 text-start shadow-sm">
          <div className="mb-2 flex items-center justify-between gap-2">
            <nav className="flex flex-wrap items-center gap-1.5 text-xs">
              {at ? (
                <button
                  type="button"
                  className="inline-flex items-center gap-1 text-muted-foreground enabled:hover:text-foreground enabled:hover:underline"
                  onClick={props.onBack}
                >
                  ✓ <Trans>Source</Trans>:<span className="text-foreground">{at.done}</span>
                </button>
              ) : (
                <span className="font-semibold text-foreground">
                  1. <Trans>Source</Trans>
                </span>
              )}
              <span className="text-muted-foreground">›</span>
              <span className={at ? 'font-semibold text-foreground' : 'text-muted-foreground'}>
                2. {at?.crumb ?? t`Set up`}
              </span>
            </nav>
            <span className="shrink-0 text-xs text-muted-foreground">
              <Trans>
                Step {at ? 2 : 1} of {2}
              </Trans>
            </span>
          </div>
          <h2 className="mb-3 text-base font-semibold">{at?.title ?? t`What should ${h} run on?`}</h2>
          {step === 'pick' && <PickStep ask={ask} h={h} onPick={setStep} />}
          {step === 'signin' && <SignInStep {...props} />}
          {step === 'key' && <KeyStep {...props} />}
          {step === 'budget' && <BudgetStep {...props} />}
        </section>
      </DialogContent>
    </Dialog>
  );
}

function PickStep({ ask, h, onPick }: { ask: SourceAsk; h: string; onPick: (step: WizardStep) => void }) {
  const { t } = useLingui();
  const { login, keys } = useTokenSources(ask.kind);
  const { choose, busy, error } = useChoose(ask);
  const { Icon, iconClassName } = providerMetaFor(workerOf(ask.kind));
  const tiles = [
    login && {
      id: 'signin',
      icon: <Icon className={cn('h-7 w-7 shrink-0', iconClassName)} />,
      title: login.eligible ? t`Use my ${h} login` : t`Sign in to ${h}`,
      hint: login.eligible ? t`Signed in` : t`Signed out`,
      go: () => (login.eligible ? void choose(login.endpoint_typeid) : onPick('signin')),
    },
    keys.length > 0 && {
      id: 'key',
      icon: <KeyRound className="h-7 w-7 shrink-0 text-amber-500" />,
      title: t`Set an API key`,
      hint: keys.map(({ provider }) => (provider === 'vertex' ? 'Vertex' : providerName(provider))).join(', '),
      go: () => onPick('key'),
    },
    {
      id: 'tokens',
      icon: <Cloud className="h-7 w-7 shrink-0 text-sky-500" />,
      title: t`Set Flowpad tokens`,
      hint: t`Your budgets`,
      go: () => onPick('budget'),
    },
  ].filter((tile) => !!tile);
  return (
    <div className="flex flex-col gap-3">
      <div className="flex gap-3">
        {tiles.map((tile) => (
          <button
            key={tile.id}
            type="button"
            disabled={busy}
            onClick={tile.go}
            data-testid={`token-source-pick-${tile.id}`}
            className="flex flex-1 flex-col items-start gap-2 rounded-lg border border-border bg-background p-4 text-left hover:bg-accent"
          >
            {tile.icon}
            <span className="text-sm font-semibold text-foreground">{tile.title}</span>
            <span className="text-xs text-muted-foreground">{tile.hint}</span>
          </button>
        ))}
      </div>
      <Problem text={error} />
    </div>
  );
}

function SignInStep({ ask, onBack }: StepProps) {
  const { t } = useLingui();
  const { login } = useTokenSources(ask.kind);
  const { choose, busy, error } = useChoose(ask);
  const { capability, state, statusReason, pasted, setPasted, signIn, copyAndOpen, submitCode } = useHarnessSignIn(
    ask.kind,
  );
  const url = capability?.login_url;
  const [opening, setOpening] = useState(false);
  const started = useRef(false);

  const openPage = () => {
    started.current = true;
    if (url && state === LoginState.SigningIn) return void copyAndOpen();
    setOpening(true);
    void signIn();
  };
  useEffect(() => {
    if (!opening || !url) return;
    setOpening(false);
    void copyAndOpen();
  }, [opening, url, copyAndOpen]);

  // The login came back: it is the answer, no further click. Once its row can pay, not before.
  const ready = started.current && state === LoginState.SignedIn && login?.eligible ? login.endpoint_typeid : null;
  const chooseRef = useRef(choose);
  chooseRef.current = choose;
  useEffect(() => {
    if (ready) void chooseRef.current(ready);
  }, [ready]);

  const waiting = opening || state === LoginState.SigningIn;
  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-center gap-3">
        <Button onClick={openPage} disabled={opening} data-testid="token-source-open-page">
          <Trans>Open the sign-in page</Trans>
        </Button>
        {capability?.login_code && <span className="font-mono text-lg font-bold">{capability.login_code}</span>}
      </div>
      {(capability?.login_accepts_code ?? true) && (
        <label className="flex flex-col gap-1.5">
          <span className="text-xs text-muted-foreground">
            <Trans>Paste the code your browser shows</Trans>
          </span>
          <Input
            value={pasted}
            onChange={(e) => setPasted(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && state === LoginState.SigningIn && void submitCode()}
            data-testid="token-source-code"
          />
        </label>
      )}
      <Problem text={error || (started.current && !waiting ? (statusReason ?? '') : '')} />
      <Ways onBack={onBack}>
        <Button
          disabled={!pasted.trim() || busy || state !== LoginState.SigningIn}
          onClick={() => void submitCode()}
          data-testid="token-source-signin-done"
        >
          {t`Done`}
        </Button>
        {started.current && waiting && <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />}
      </Ways>
    </div>
  );
}

function KeyStep({ ask, h, onBack }: StepProps) {
  const { t } = useLingui();
  const { keys } = useTokenSources(ask.kind);
  const { choose, busy: choosing, error, setError } = useChoose(ask);
  const [picked, setPicked] = useState<string | null>(null);
  const [key, setKey] = useState('');
  const [testing, setTesting] = useState(false);
  const row = keys.find(({ provider }) => provider === picked) ?? keys[0];
  const saved = !!row?.source.eligible;
  const busy = testing || choosing;

  // Tested before it is kept or used: a refused key replaces nothing.
  const use = async () => {
    const provider = row.provider as LMApiProvider;
    setTesting(true);
    setError('');
    try {
      const typed = key.trim();
      const verdict = await lmKeysService.testLmApi(provider, typed || undefined);
      if (!verdict.valid) {
        const refused = verdict.status === 401 || verdict.status === 403;
        setError(
          refused
            ? t`${providerName(provider)} refused this key. Check it and try again.`
            : (verdict.message ?? t`This key could not be tested.`),
        );
        return;
      }
      const typeid = typed
        ? new TypeId('llm_endpoint', (await lmKeysService.setLmApi(typed, provider)).endpoint_id).toString()
        : row.source.endpoint_typeid;
      await choose(typeid);
    } catch (e) {
      setError(errorMessage(e, ''));
    } finally {
      setTesting(false);
    }
  };

  return (
    <div className="flex flex-col gap-3">
      <Tiles
        rows={keys.map(({ provider }) => ({ id: provider, title: providerName(provider) }))}
        picked={row?.provider}
        onPick={(provider) => {
          setPicked(provider);
          setKey('');
          setError('');
        }}
      />
      <div className="flex flex-col gap-1.5">
        <Input
          type="password"
          autoComplete="off"
          value={key}
          onChange={(e) => {
            setKey(e.target.value);
            setError('');
          }}
          onKeyDown={(e) => e.key === 'Enter' && (key.trim() || saved) && !busy && void use()}
          placeholder={saved ? t`The key saved on this computer` : t`Paste the key`}
          aria-label={t`${providerName(row?.provider ?? '')} API key for ${h}`}
          className={cn(error && 'border-red-500')}
          data-testid="token-source-key"
        />
        <Problem text={error} />
      </div>
      <Ways onBack={onBack} untilRestart>
        <Button disabled={busy || !(key.trim() || saved)} onClick={() => void use()} data-testid="token-source-use-key">
          {busy && <Loader2 className="h-4 w-4 animate-spin" />}
          <Trans>Use this key</Trans>
        </Button>
      </Ways>
    </div>
  );
}

function BudgetStep({ ask, onBack }: StepProps) {
  const { t } = useLingui();
  const { budgets, status } = useTokenSources(ask.kind);
  const { choose, busy, error } = useChoose(ask);
  const [picked, setPicked] = useState<string | null>(null);
  const budget = budgets.find(({ source }) => source.endpoint_typeid === picked) ?? budgets[0];
  // Nothing the hub offers at all: this computer is not signed in to Flowpad.
  const signedOut = !status?.available.some((offer) => offer.kind === 'hub');
  return (
    <div className="flex flex-col gap-3">
      {budget ? (
        <Tiles
          rows={budgets.map(({ source, name, left }) => ({ id: source.endpoint_typeid, title: name, hint: left }))}
          picked={budget.source.endpoint_typeid}
          onPick={setPicked}
        />
      ) : (
        <p className="text-sm text-muted-foreground" data-testid="token-source-no-budget">
          {signedOut ? t`Sign in to Flowpad to use your budgets.` : t`None of your budgets has tokens left.`}
        </p>
      )}
      <Problem text={error} />
      <Ways onBack={onBack} untilRestart={!!budget}>
        {budget ? (
          <Button
            disabled={busy}
            onClick={() => void choose(budget.source.endpoint_typeid)}
            data-testid="token-source-use-budget"
          >
            <span className="max-w-64 truncate">{t`Use ${budget.name}`}</span>
          </Button>
        ) : (
          signedOut && (
            <Button onClick={() => void oauthService.connect(OAUTH_PROVIDERS.FLOWPAD_CLOUD)}>
              <Trans>Sign in to Flowpad</Trans>
            </Button>
          )
        )}
      </Ways>
    </div>
  );
}

/** One choice of a few, the picked one tinted. */
function Tiles({
  rows,
  picked,
  onPick,
}: {
  rows: { id: string; title: string; hint?: string }[];
  picked?: string;
  onPick: (id: string) => void;
}) {
  return (
    <div className="grid grid-cols-3 gap-3">
      {rows.map(({ id, title, hint }) => (
        <button
          key={id}
          type="button"
          aria-pressed={id === picked}
          onClick={() => onPick(id)}
          data-testid={`token-source-tile-${id}`}
          className={cn(
            'flex min-w-0 flex-col gap-1 rounded-lg border p-3 text-left',
            id === picked ? 'border-primary/50 bg-primary/10' : 'border-border bg-background hover:bg-accent',
          )}
        >
          <span
            className={cn('truncate text-sm font-semibold', id === picked ? 'text-primary' : 'text-foreground')}
            title={title}
          >
            {title}
          </span>
          {hint && <span className="text-xs text-muted-foreground">{hint}</span>}
        </button>
      ))}
    </div>
  );
}

function Ways({ onBack, untilRestart, children }: { onBack: () => void; untilRestart?: boolean; children: ReactNode }) {
  return (
    <div className="flex items-center gap-2">
      <Button variant="secondary" onClick={onBack} data-testid="token-source-back">
        ← <Trans>Back</Trans>
      </Button>
      {children}
      {untilRestart && (
        <span className="ms-1 text-xs text-muted-foreground">
          <Trans>Used until you restart Flowpad</Trans>
        </span>
      )}
    </div>
  );
}

const Problem = ({ text }: { text: string }) =>
  text ? (
    <p className="text-xs text-red-500" data-testid="token-source-problem">
      {text}
    </p>
  ) : null;
