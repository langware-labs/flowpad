/**
 * Share a deployment. People are added by name or email; anyone else comes in by invite codes the owner hands out, or by
 * one public link. All may be on together. What whoever is let in gets is the deployment's mode: their own machine, a
 * copy of this one (private), or a conversation with the one agent everybody shares (shared). The codes and the link are
 * managed on the deployment's page.
 */
import { Deployment, type Agent, type NewPublicInviteCode, type PublicDeploymentsState } from '@sdk';
import { Trans, Plural, useLingui } from '@lingui/react/macro';
import { ArrowLeft, Check, Copy, Loader2 } from 'lucide-react';
import { type ReactNode, useCallback, useEffect, useMemo, useState } from 'react';

import { fundingSources } from '@src/components/llm-endpoints/funding-sources';
import { endpointTypeId } from '@src/components/llm-endpoints/llm-endpoints-pointer';
import { useLlmEndpoints } from '@src/components/llm-endpoints/use-llm-endpoints';
import { Button } from '@src/components/ui/button';
import { CopyButton, useCopied } from '@src/components/ui/copy-button';
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '@src/components/ui/dialog';
import { Input } from '@src/components/ui/input';
import { Textarea } from '@src/components/ui/textarea';
import { errorMessage } from '@src/lib/error-message';
import { cn } from '@src/lib/utils';
import { useDockNavigation } from '@src/navigation/useDockNavigation';

import {
  codeLink,
  DEFAULT_CAP_USD,
  DEFAULT_MAX_DEPLOYMENTS,
  joinsOneMachine,
  openPcLink,
  opensByLink,
  turnOnPublicDeployments,
  useVisitorRole,
} from './agent-public-access';
import { saveCodeNames } from './FreshCodes';
import { parseOwnCodes } from './InviteCodesDialog';
import { KeysTheyCanRead } from './KeysTheyCanRead';
import { SharePeople, SharePeopleDone } from './SharePeople';
import { useSharePeople } from './use-share-people';

enum ShareStep {
  Choose = 'choose',
  Link = 'link',
  Codes = 'codes',
  Ready = 'ready',
}

const DEFAULT_CODES = 3;
/** How many codes the hub makes in one go. */
const MAX_CODES = 100;

export function ShareDeploymentDialog({
  agent,
  deployment,
  onClose,
}: {
  agent: Agent;
  deployment: Deployment;
  onClose: () => void;
}) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const { copied, copy } = useCopied();
  const people = useSharePeople(deployment);
  const joins = joinsOneMachine(deployment);
  const byLink = opensByLink(deployment);
  const [step, setStep] = useState(ShareStep.Choose);
  const [state, setState] = useState<PublicDeploymentsState | null>(null);
  const [role, setRole, roleKnown] = useVisitorRole(agent, true);
  const [max, setMax] = useState<number | null>(DEFAULT_MAX_DEPLOYMENTS);
  const [cap, setCap] = useState<number | null>(DEFAULT_CAP_USD);
  const [count, setCount] = useState<number | null>(DEFAULT_CODES);
  const [own, setOwn] = useState('');
  const [codes, setCodes] = useState<NewPublicInviteCode[]>([]);
  const [names, setNames] = useState<Record<string, string>>({});
  // The names were refused: leaving again goes without them, so nobody is held on this screen.
  const [unnamed, setUnnamed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  // Where the agent is shared from already: its one link opens one deployment.
  const [elsewhere, setElsewhere] = useState<Deployment | null>(null);

  const read = useCallback(async () => {
    setError(null);
    try {
      const next = await agent.publicDeployments();
      const settings = next.settings;
      if (settings) {
        setMax(settings.max_deployments);
        setCap(settings.cap_usd ?? DEFAULT_CAP_USD);
      }
      const from = settings?.allow_visitor_deployment ? settings.deployment_id : null;
      setElsewhere(from && from !== deployment.id ? await Deployment.getById<Deployment>(from) : null);
      setState(next);
    } catch (e) {
      setError(errorMessage(e, t`Could not read how this agent is shared.`));
    }
  }, [agent, deployment.id, t]);
  useEffect(() => {
    if (byLink) void read();
  }, [byLink, read]);

  const { endpoints, isLoading: endpointsLoading } = useLlmEndpoints();
  const settings = state?.settings ?? null;
  const firstSource = useMemo(() => fundingSources(endpoints)[0], [endpoints]);
  const source = settings?.llm_source || (firstSource ? endpointTypeId(firstSource.id) : '');
  const linkOn = settings?.allow_visitor_deployment === true && settings.mode === 'link';
  const link = openPcLink(agent);
  const ownCodes = useMemo(() => parseOwnCodes(own), [own]);
  const asked = ownCodes.codes.length || count || 0;

  const limitsOk = (max === null || max >= 1) && cap !== null && cap > 0;
  // Nobody who joins the one machine is given one to pay for.
  const ready = !!state && roleKnown && !!link && (joins || (!!source && limitsOk)) && !busy;
  const codesOk = asked >= 1 && asked <= MAX_CODES;

  /** One change at a time; a refusal is said here, in the dialog it happened in. */
  const act = async (run: () => Promise<void>, failure: string) => {
    setBusy(true);
    setError(null);
    try {
      await run();
    } catch (e) {
      setError(errorMessage(e, failure));
    } finally {
      setBusy(false);
    }
  };

  /** Turn sharing on from this deployment. Codes never take a public link away, nor the link the codes. */
  const turnOn = async (mode: 'link' | 'code') => {
    const stamped = await turnOnPublicDeployments(
      agent,
      {
        mode,
        deployment_id: deployment.id,
        ...(joins ? {} : { max_deployments: max, llm_source: source, cap_usd: cap as number }),
      },
      settings,
      role,
    );
    setRole(stamped);
    setState(await agent.publicDeployments());
  };

  const copyLink = () =>
    act(
      async () => {
        await turnOn('link');
        await copy(link as string);
      },
      t`Could not turn the link on.`,
    );

  const generate = () =>
    act(
      async () => {
        await turnOn(linkOn ? 'link' : 'code');
        setCodes(await agent.addPublicCodes(asked, ownCodes.names, undefined, ownCodes.codes));
        setNames({});
        setUnnamed(false);
        setOwn('');
        setStep(ShareStep.Ready);
      },
      t`Could not make the codes.`,
    );

  const linkOf = (code: NewPublicInviteCode) => codeLink(link ?? '', code.code, joins);
  const nameOf = (code: NewPublicInviteCode) => (names[code.id] ?? code.name ?? '').trim();

  /** Leave the codes: the names typed beside them are kept first. */
  const leave = (then: () => void) => {
    if (busy) return;
    if (step !== ShareStep.Ready || unnamed) return then();
    void act(
      async () => {
        await saveCodeNames(agent, codes, names).catch((e: unknown) => {
          setUnnamed(true);
          throw e;
        });
        then();
      },
      t`Could not name the codes.`,
    );
  };

  const back = () =>
    leave(() => {
      setError(null);
      setStep(ShareStep.Choose);
    });

  const limits = !joins && (
    <>
      <NumberField
        label={t`Machines at once, at most`}
        value={max}
        onChange={setMax}
        min={1}
        placeholder={t`no limit`}
        testId="share-max"
      />
      <NumberField label={t`$ per person`} value={cap} onChange={setCap} min={0} step={0.5} testId="share-cap" />
    </>
  );

  return (
    <Dialog open onOpenChange={(open) => !open && leave(onClose)}>
      <DialogContent
        className={cn(
          'flex flex-col gap-4',
          step === ShareStep.Ready ? 'sm:max-w-[720px]' : step === ShareStep.Codes ? 'sm:max-w-xl' : 'sm:max-w-lg',
        )}
        data-testid="share-deployment-dialog"
        data-step={step}
      >
        <div className="flex flex-col items-start gap-2">
          {step !== ShareStep.Choose && (
            <button
              type="button"
              className="inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground"
              onClick={back}
              data-testid="share-back"
            >
              <ArrowLeft className="h-4 w-4 rtl:-scale-x-100" />
              <Trans>Share</Trans>
            </button>
          )}
          <DialogTitle className="pe-6">
            {step === ShareStep.Choose ? (
              <Trans>Share {deployment.name}</Trans>
            ) : step === ShareStep.Link ? (
              <Trans>Public link</Trans>
            ) : (
              <Trans>Invite codes</Trans>
            )}
          </DialogTitle>
          <DialogDescription
            className={
              step === ShareStep.Link || step === ShareStep.Codes || (joins && step === ShareStep.Choose)
                ? undefined
                : 'sr-only'
            }
          >
            {step === ShareStep.Link ? (
              joins ? (
                <Trans>Anyone with the link can sign in and talk to it.</Trans>
              ) : (
                <Trans>Anyone with the link can open it, and gets their own machine.</Trans>
              )
            ) : !joins ? (
              <Trans>Each code opens its own machine. Give one code to each user.</Trans>
            ) : step === ShareStep.Choose ? (
              <Trans>
                Everyone you let in works with the same agent, on the same machine, in their own conversation.
              </Trans>
            ) : (
              <Trans>Each code lets one person sign in and talk to it. Give one code to each user.</Trans>
            )}
            {step === ShareStep.Choose && !byLink && (
              <>
                {' '}
                <Trans>It runs on your own machine.</Trans>
              </>
            )}
          </DialogDescription>
        </div>

        {step === ShareStep.Choose && (
          <div className="flex flex-col gap-3">
            <p className="text-sm font-medium">
              {joins ? <Trans>Who can talk to it</Trans> : <Trans>Who can open it</Trans>}
            </p>
            <SharePeople people={people} />
            {!joins && <KeysTheyCanRead agent={agent} deployment={deployment} />}
            {!byLink ? null : elsewhere ? (
              <p className="text-sm" data-testid="share-elsewhere">
                <Trans>
                  This agent is already shared from{' '}
                  <button
                    type="button"
                    className="text-primary underline-offset-2 hover:underline"
                    onClick={() => navigation.openDock(elsewhere.projectPagePointer ?? elsewhere.dockPointer)}
                  >
                    {elsewhere.name}
                  </button>
                  . Turn sharing off there to share it from here.
                </Trans>
              </p>
            ) : (
              <div className="grid grid-cols-2 gap-2">
                <Choice
                  title={t`Invite codes`}
                  text={t`You hand out the codes.`}
                  disabled={!state}
                  onClick={() => setStep(ShareStep.Codes)}
                  testId="share-choose-codes"
                />
                <Choice
                  title={t`Public link`}
                  text={joins ? t`Anyone with the link can talk to it.` : t`Anyone with the link can open it.`}
                  disabled={!state}
                  onClick={() => setStep(ShareStep.Link)}
                  testId="share-choose-link"
                />
              </div>
            )}
            {(people.selected.length > 0 || people.sharedWith.length > 0) && (
              <div className="flex justify-end">
                <SharePeopleDone people={people} onClose={onClose} />
              </div>
            )}
          </div>
        )}

        {step === ShareStep.Link && (
          <>
            {limits && <div className="flex gap-3">{limits}</div>}
            <Input
              readOnly
              className="h-8 text-xs text-muted-foreground"
              aria-label={t`Public link`}
              value={link ?? ''}
              onFocus={(e) => e.target.select()}
              data-testid="share-link"
            />
            <div className="flex justify-end">
              <Button disabled={!ready} onClick={() => void copyLink()} data-testid="share-link-copy">
                {busy ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : copied ? (
                  <Check className="h-4 w-4" />
                ) : (
                  <Copy className="h-4 w-4" />
                )}
                {copied ? <Trans>Copied</Trans> : <Trans>Copy link</Trans>}
              </Button>
            </div>
          </>
        )}

        {step === ShareStep.Codes && (
          <>
            <div className="flex items-end gap-3">
              <NumberField
                label={t`Number of codes`}
                value={ownCodes.codes.length || count}
                onChange={setCount}
                min={1}
                max={MAX_CODES}
                disabled={ownCodes.codes.length > 0}
                testId="share-count"
              />
              {limits}
            </div>
            <label className="flex flex-col gap-1.5 text-xs text-muted-foreground">
              <Trans>Or your own codes, one per line (CODE, name):</Trans>
              <Textarea
                rows={3}
                className="font-mono text-xs text-foreground"
                placeholder="BCDF-2345, Spare1"
                value={own}
                onChange={(e) => setOwn(e.target.value)}
                data-testid="share-own-codes"
              />
            </label>
            <div className="flex justify-end">
              <Button disabled={!ready || !codesOk} onClick={() => void generate()} data-testid="share-generate">
                {busy && <Loader2 className="h-4 w-4 animate-spin" />}
                <Trans>Generate codes</Trans>
              </Button>
            </div>
          </>
        )}

        {(step === ShareStep.Link || step === ShareStep.Codes) && !joins && state && !endpointsLoading && !source && (
          <p className="text-xs text-destructive" data-testid="share-no-source">
            <Trans>Add an LLM endpoint you administer first (LLM Endpoints): each person is paid for from it.</Trans>
          </p>
        )}

        {step === ShareStep.Ready && (
          <>
            <div className="rounded-md border border-amber-500/40 bg-amber-500/10 p-3" data-testid="share-codes-ready">
              <p className="mb-2 text-xs font-medium">
                <Plural
                  value={codes.length}
                  one="# link is ready. Copy it now — it won't be shown again."
                  other="# links are ready. Copy them now — they won't be shown again."
                />
              </p>
              <ul className="flex max-h-[50vh] flex-col gap-1.5 overflow-y-auto">
                {codes.map((c) => (
                  <li key={c.id} className="flex items-center gap-2" data-testid="share-code">
                    <Input
                      className="h-8 w-36 shrink-0 text-xs"
                      placeholder={t`Name (optional)`}
                      aria-label={t`Name for ${c.code}`}
                      value={names[c.id] ?? c.name ?? ''}
                      onChange={(e) => {
                        setNames((now) => ({ ...now, [c.id]: e.target.value }));
                        setUnnamed(false);
                      }}
                      data-testid="share-code-name"
                    />
                    {/* A long address gives way; the code that tells the links apart never does. */}
                    <span className="flex min-w-0 flex-1 font-mono text-xs" dir="ltr" title={linkOf(c)}>
                      <span className="truncate">{link?.replace(/^https?:\/\//, '')}</span>
                      <span className="shrink-0">{linkOf(c).slice(link?.length)}</span>
                    </span>
                    <CopyButton
                      value={linkOf(c)}
                      title={t`Copy the link of ${c.code}`}
                      label={<Trans>Copy</Trans>}
                      className="inline-flex h-8 shrink-0 items-center gap-1.5 rounded-md border border-input bg-background px-3 text-xs hover:bg-accent"
                      testId="share-code-copy"
                    />
                  </li>
                ))}
              </ul>
            </div>
            <div className="flex justify-end gap-2">
              <Button variant="outline" disabled={busy} onClick={() => leave(onClose)} data-testid="share-done">
                <Trans>Done</Trans>
              </Button>
              <Button
                disabled={busy}
                onClick={() =>
                  void copy(codes.map((c) => [nameOf(c), linkOf(c)].filter(Boolean).join('  ')).join('\n'))
                }
                data-testid="share-copy-all"
              >
                {copied ? <Check className="h-4 w-4" /> : <Copy className="h-4 w-4" />}
                {copied ? <Trans>Copied</Trans> : <Trans>Copy all links</Trans>}
              </Button>
            </div>
          </>
        )}

        {error && (
          <p className="text-xs text-destructive" role="alert" data-testid="share-error">
            {error} {unnamed && <Trans>The names were not saved. Press Done again to close without them.</Trans>}
            {!state && (
              <button type="button" className="text-primary hover:underline" onClick={() => void read()}>
                <Trans>Try again</Trans>
              </button>
            )}
          </p>
        )}
      </DialogContent>
    </Dialog>
  );
}

function Choice({
  title,
  text,
  disabled,
  onClick,
  testId,
}: {
  title: ReactNode;
  text: ReactNode;
  disabled: boolean;
  onClick: () => void;
  testId: string;
}) {
  return (
    <button
      type="button"
      disabled={disabled}
      onClick={onClick}
      className="flex flex-1 flex-col items-start gap-1 rounded-md border p-3 text-start transition-colors hover:bg-muted/60 disabled:opacity-50"
      data-testid={testId}
    >
      <span className="text-sm font-medium">{title}</span>
      <span className="text-xs text-muted-foreground">{text}</span>
    </button>
  );
}

function NumberField({
  label,
  value,
  onChange,
  testId,
  ...input
}: {
  label: string;
  value: number | null;
  onChange: (value: number | null) => void;
  testId: string;
  min: number;
  max?: number;
  step?: number;
  placeholder?: string;
  disabled?: boolean;
}) {
  return (
    <label className="flex flex-1 flex-col gap-1.5 text-xs text-muted-foreground">
      {label}
      <Input
        type="number"
        className="h-8 text-sm text-foreground"
        value={value ?? ''}
        onChange={(e) => onChange(e.target.value === '' ? null : Number(e.target.value))}
        data-testid={testId}
        {...input}
      />
    </label>
  );
}
