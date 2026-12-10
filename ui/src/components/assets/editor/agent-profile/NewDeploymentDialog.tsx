import {
  Agent,
  ComputeNodeSize,
  QueryRequest,
  ComputeProviderType,
  TypeId,
  type AgentRequirement,
  type AgentTokenAllocation,
  type CloudDeployProvider,
  type DeploymentSourceKind,
  type Project,
  AgentMode,
} from '@sdk';
import { Trans, useLingui } from '@lingui/react/macro';
import { useEffect, useMemo, useState } from 'react';
import { useAttachedChannels } from '@src/components/stream-inbox-view/AttachedChannelsBar';
import { ChevronLeft, ChevronRight, Loader2, Rocket } from 'lucide-react';

import { errorMessage } from '@src/lib/error-message';
import { cn } from '@src/lib/utils';
import { notify } from '@src/notifications';
import { Button } from '@src/components/ui/button';
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@src/components/ui/dialog';
import { Input } from '@src/components/ui/input';
import { Label } from '@src/components/ui/label';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@src/components/ui/select';
import { useDeployProviders } from '@src/hooks/use-deploy-providers';
import { useEntitiesQuery } from '@src/hooks/entity-hooks';

import { AgentModeFields, DEFAULT_AGENT_MODE, type AgentModeValue } from './AgentModeFields';
import type { ActivityProgressSpec } from '@sdk/activity';
import { useWatch } from '@sdk/react/hooks';

import { AgentDeployChecklist } from './AgentDeployChecklist';
import { DeployProgress } from './DeployProgress';
import { DeploymentSecretsGate, DeploySecretsLine } from './DeploymentSecretsGate';
import {
  DeploymentEnvironmentTable,
  envRows,
  referencedValues,
  type EnvRef,
  type EnvRow,
} from './DeploymentEnvironmentTable';
import { notReadyOf, typedValues, type NotReadyRefusal } from './DeploymentValueFields';
import { findDeploymentMove, MoveDeploymentDialog, type DeploymentMove } from './MoveDeployment';
import { TokenAllocationField, tokenAllocationComplete, useTokenAllocationProblem } from './TokenAllocationField';
import { AGENT_MACHINE_SIZES, MACHINE_SIZE_PRICE, MACHINE_SIZE_SPECS, type MachineBilling } from './agent-vocabularies';
import { machineSizeName } from './MachineSizeChips';

/** A cloud machine's credential environment when nobody names one. */
const DEFAULT_CLOUD_ENVIRONMENT = 'production';
const ENVIRONMENT_RE = /^[a-z][a-z0-9_-]{0,39}$/;
const RESERVED_ENVIRONMENTS = new Set(['project', 'user', 'development']);
/** The pick-list row that opens a field for a name of one's own. */
const OTHER_ENVIRONMENT = '__other__';

/** The hub provider behind each billing: hourly sandboxes, or monthly always-on VMs. */
const BILLING_PROVIDER: Record<MachineBilling, CloudDeployProvider> = {
  hourly: ComputeProviderType.E2B,
  monthly: ComputeProviderType.GCP_VM,
};
const BILLINGS: MachineBilling[] = ['hourly', 'monthly'];

/** The pick-list row for "no main agent" — a web-only deployment. */
const NO_AGENT = '__none__';
const SOURCE_KINDS: DeploymentSourceKind[] = ['commit', 'tag', 'release'];

interface NewDeploymentDialogProps {
  /** The project being deployed — the whole of it, at one source. */
  project: Project;
  /** An agent id to preset as the main agent ("Deploy this agent"); else the project's recommendation. */
  presetMainAgentId?: string | null;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** Called with the new deployment's id once launched. */
  onLaunched: (deploymentId?: string) => void | Promise<void>;
}

/**
 * New deployment of a project — a cloud machine, in two steps: (1) how it bills and its size, with the price;
 * (2) what launching it needs: its main agent (the project's recommendation unless changed, or none), its
 * source (a commit — the project's HEAD by default — a tag or a release), the publish checklist,
 * environment, values and tokens, then Launch. Running on this computer is the Deployments page's switch.
 */
export function NewDeploymentDialog({
  project,
  presetMainAgentId,
  open,
  onOpenChange,
  onLaunched,
}: NewDeploymentDialogProps) {
  const { t } = useLingui();
  // The project's agents, for the main-agent pick-list.
  const agentsRequest = useMemo(
    () => new QueryRequest({ type: Agent.type, scope: [project.typeId], name: 'NewDeploymentDialog.agents' }),
    [project.typeId],
  );
  const { data: agents = [] } = useEntitiesQuery<Agent>(agentsRequest, { enabled: open });
  // `undefined`: not chosen yet — the preset, else the project's recommendation, once read.
  const [mainChoice, setMainChoice] = useState<string | undefined>(
    presetMainAgentId ? `${Agent.type}-${presetMainAgentId}` : undefined,
  );
  const [recommended, setRecommended] = useState<string | null>(null);
  const mainAgentId = mainChoice === undefined ? recommended : mainChoice === NO_AGENT ? null : mainChoice;
  const mainAgent = agents.find((a) => `${Agent.type}-${a.id}` === mainAgentId) ?? null;
  const [sourceKind, setSourceKind] = useState<DeploymentSourceKind>('commit');
  const [sourceRef, setSourceRef] = useState('');
  const [headCommit, setHeadCommit] = useState('');
  const [step, setStep] = useState<'machine' | 'audience' | 'setup'>('machine');
  // Who uses it: `me` is one machine for its owner alone (no outside channels), `team` one machine everyone reaches.
  const [audience, setAudience] = useState<'me' | 'team'>('team');
  const [billing, setBilling] = useState<MachineBilling>('hourly');
  const [size, setSize] = useState<ComputeNodeSize | null>(null);
  const [launching, setLaunching] = useState(false);
  // A taken-on deploy keeps the dialog open: its steps (screen 15) until the machine is placed, or Hide.
  const [ended, setEnded] = useState(false);
  const [progress, setProgress] = useState<{ activity: DeployActivity; deploymentId?: string } | null>(null);
  // Tri-state from the checklist: `null` (still checking) never disables Launch.
  const [ready, setReady] = useState<boolean | null>(null);
  // Required credentials with no value in the project yet: Launch still goes ahead.
  const [secretsMissing, setSecretsMissing] = useState(0);
  const [environment, setEnvironment] = useState(DEFAULT_CLOUD_ENVIRONMENT);
  const [environments, setEnvironments] = useState([DEFAULT_CLOUD_ENVIRONMENT]);
  const [environmentChosen, setEnvironmentChosen] = useState(false);
  const [namingEnvironment, setNamingEnvironment] = useState(false);
  // What the agent needs on a machine, by name: said before Launch rather than only in its refusal.
  const [needs, setNeeds] = useState<AgentRequirement[]>([]);
  // Typed here, sent with Launch: nothing is stored, and no row exists, until then. Blank keeps what is there.
  const [typed, setTyped] = useState<Record<string, string>>({});
  // Named in the Environment table by where they live (a vault key): read at Launch, never typed here.
  const [refs, setRefs] = useState<Record<string, EnvRef>>({});
  const [ownKeys, setOwnKeys] = useState<string[]>([]);
  // Required credentials the project holds no value for, by name (the Secrets line reads them).
  const [missingNames, setMissingNames] = useState<string[]>([]);
  // `null`: unchecked — the deployed agent spends its owner's capped default.
  const [tokenAllocation, setTokenAllocation] = useState<AgentTokenAllocation | null>(null);
  const [agentMode, setAgentMode] = useState<AgentModeValue>(DEFAULT_AGENT_MODE);
  // The Setup step by topic. Every section stays mounted — the checklist reports readiness for Launch
  // from whichever tab is showing — only the one in view is drawn.
  const [setupTab, setSetupTab] = useState<SetupTab>('agent');
  // The agent's built-in email: Private would refuse a scheduled send to anyone but the machine's own person.
  const mainAgentTypeId = useMemo(() => (mainAgent ? new TypeId(Agent.type, mainAgent.id) : null), [mainAgent]);
  // The deploy reports on its project, and its first steps run inside the request: watch from Launch, not from the answer.
  useWatch(project.typeId, launching || !!progress);
  const { rows: mainAgentChannels, specFor: channelSpecFor } = useAttachedChannels(mainAgentTypeId);
  // A provisioned channel is the agent's own address (its built-in email) — asked of the driver, never by name.
  const sendsEmail = mainAgentChannels.some((s) => channelSpecFor(s.provider)?.provisioned);
  // Private launches no machine: each person's starts on their first message.
  const privately = !!mainAgentId && agentMode.mode === AgentMode.Private;
  const allocationProblem = useTokenAllocationProblem(tokenAllocation);
  // The Environment link's counter: red while a required value is missing (and then it hides blue), else blue for
  // optional values nobody has set yet. A value typed or named in the table counts as set.
  const rows = useMemo(() => envRows(needs), [needs]);
  const madeAtLaunch = (row: EnvRow) =>
    row.hubMade && !ownKeys.includes(row.variable) && !typed[row.variable] && !refs[row.variable];
  const isSet = (variable: string) =>
    !!typed[variable] || !!refs[variable] || rows.some((r) => r.variable === variable && madeAtLaunch(r));
  // A credential whose every variable is set here (typed, named, or made at launch) is no longer "missing".
  const covered = [...new Set(rows.map((r) => r.credential))].filter((name) =>
    rows.filter((r) => r.credential === name).every((r) => isSet(r.variable)),
  );
  const requiredLeft = rows.filter(
    (r) => !r.optional && !isSet(r.variable) && (r.kind === 'variable' || missingNames.includes(r.credential)),
  ).length;
  const optionalLeft = rows.filter((r) => r.optional && !isSet(r.variable)).length;
  const environmentValid = ENVIRONMENT_RE.test(environment) && !RESERVED_ENVIRONMENTS.has(environment);
  // The deploy's own refusal (409 `not_ready`): what that placement's machine still lacks. Never
  // asked ahead of a Launch — planning mints the hub's row for an environment, so it waits for one.
  const [refused, setRefused] = useState<NotReadyRefusal | null>(null);
  // The agent already runs on a person's own machine: asked before anything is deployed, and remembered so the
  // retry of a refused launch moves it too.
  const [asking, setAsking] = useState<DeploymentMove | null>(null);
  const [movingId, setMovingId] = useState<string | null>(null);
  // A refusal is about values: show the tab that can fix it, wherever Launch was pressed.
  useEffect(() => {
    if (!refused) return;
    setSetupTab('values');
    setStep('setup');
  }, [refused]);
  // The hub publishes which providers a deployment may use; only their billings are offered.
  const { providers, isLoading: providersLoading } = useDeployProviders();
  const billings = BILLINGS.filter((b) => providers.includes(BILLING_PROVIDER[b]));
  const shownBilling = billings.includes(billing) ? billing : (billings[0] ?? billing);
  const machine = size ? { provider: BILLING_PROVIDER[shownBilling], size } : null;
  const cloud = step !== 'machine' && machine !== null;
  const price = size ? MACHINE_SIZE_PRICE[shownBilling][size] : null;

  useEffect(() => {
    if (!cloud) return;
    let alive = true;
    // Neither answer is needed to deploy: without them the defaults above stand.
    void project
      .deployDefaults()
      .then((defaults) => {
        if (!alive) return;
        setEnvironments(defaults.environments);
        setEnvironment((current) => (environmentChosen ? current : defaults.environment));
        setRecommended(defaults.main_agent_id ?? null);
        setHeadCommit(defaults.source_ref ?? '');
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [project, cloud, environmentChosen]);

  // What the machine needs follows the main agent: the project's credentials plus that agent's.
  useEffect(() => {
    if (!cloud) return;
    let alive = true;
    void project
      .requirements(mainAgentId)
      .then((wanted) => alive && setNeeds(wanted.filter((r) => r.kind !== 'funding')))
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [project, cloud, mainAgentId]);

  const chooseEnvironment = (next: string) => {
    setEnvironmentChosen(true);
    setRefused(null);
    setNamingEnvironment(next === OTHER_ENVIRONMENT);
    if (next !== OTHER_ENVIRONMENT) setEnvironment(next);
  };

  const launch = async (confirmed?: DeploymentMove) => {
    setLaunching(true);
    try {
      if (!machine) return;
      const moving = confirmed?.deploymentId ?? (movingId === refused?.deployment.id ? movingId : null);
      if (!moving && mainAgent && !privately) {
        const move = await findDeploymentMove(project, mainAgent.id, { provider: machine.provider });
        if (move) return setAsking(move);
      }
      setMovingId(moving);
      // The size travels with the deploy: writing it into a definition would dirty the checkout being deployed.
      const data = await project.deploy({
        environment,
        provider: machine.provider,
        tokenAllocation,
        machineSize: machine.size,
        sourceKind,
        sourceRef: sourceRef.trim() || (sourceKind === 'commit' ? headCommit || null : null),
        mainAgentId,
        deploymentId: moving ?? refused?.deployment.id,
        confirmMove: moving ? true : undefined,
        values: typedValues(needs, typed),
        references: referencedValues(rows, refs),
        monitorKey: rows.some(madeAtLaunch) || undefined,
        ...(mainAgentId
          ? {
              identity: 'deployment' as const,
              agentMode: agentMode.mode,
              channels: audience === 'me' ? [] : agentMode.channels,
              idlePauseSeconds: agentMode.idleSeconds,
            }
          : {}),
      });
      // Taken on: the machine is placed in the background, after this answer.
      notify.info({
        title: privately
          ? t`Private deployment: no machine starts now. Each person's starts on their first message.`
          : t`Deployment running in the background`,
      });
      const deploymentId = data.deployment?.id ?? data.deployment_id;
      if (data.activity && !privately) return setProgress({ activity: data.activity, deploymentId });
      onOpenChange(false);
      await onLaunched(deploymentId);
    } catch (e) {
      // The refusal names the planned placement and what it lacks; its fixes go there.
      const notReady = notReadyOf(e);
      if (notReady) {
        setRefused(notReady);
        return;
      }
      notify.error({
        title: t`Could not launch the deployment`,
        message: errorMessage(e, t`Launch failed.`),
        error: e,
        forceToast: true,
      });
    } finally {
      setLaunching(false);
    }
  };

  const blocked =
    mainAgent?.enabled === false ||
    (sourceKind !== 'commit' && !sourceRef.trim()) ||
    launching ||
    !cloud ||
    ready === false ||
    !environmentValid ||
    !tokenAllocationComplete(tokenAllocation) ||
    !!allocationProblem ||
    refused?.readiness.ready === false;

  const segment = (on: boolean) =>
    cn(
      'flex-1 rounded px-3 py-1.5 text-sm transition-colors disabled:cursor-not-allowed disabled:opacity-50',
      on ? 'bg-background text-foreground shadow-sm' : 'text-muted-foreground hover:text-foreground',
    );

  const finish = () => {
    const id = progress?.deploymentId;
    setProgress(null);
    setEnded(false);
    onOpenChange(false);
    void onLaunched(id);
  };

  if (progress)
    return (
      <Dialog open={open} onOpenChange={(next) => !next && finish()}>
        <DialogContent className="max-w-lg" data-testid="new-deployment-progress">
          <DialogHeader>
            <DialogTitle>
              <Trans>New deployment</Trans>
            </DialogTitle>
          </DialogHeader>
          <p className="text-sm font-medium">
            <Trans>Launching {mainAgent?.displayName ?? project.name}…</Trans>
          </p>
          <DeployProgress activity={progress.activity} onEnded={() => setEnded(true)} />
          <DialogFooter className="border-t pt-3">
            <Button variant="outline" onClick={finish} data-testid="new-deployment-hide">
              {ended ? <Trans>Done</Trans> : <Trans>Hide</Trans>}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    );

  return (
    <Dialog open={open} onOpenChange={(next) => !launching && onOpenChange(next)}>
      <DialogContent className="max-w-lg" data-testid="new-deployment-dialog">
        <DialogHeader>
          <DialogTitle>
            <Trans>New deployment</Trans>
          </DialogTitle>
        </DialogHeader>

        <div className="flex items-center gap-1.5 text-xs text-muted-foreground" data-testid="new-deployment-steps">
          <span className={cn(step === 'machine' && 'font-medium text-foreground')}>
            {step === 'setup' && size ? (
              <Trans>
                1 Machine · {t(machineSizeName[size])} · {price}
              </Trans>
            ) : (
              <Trans>1 Machine</Trans>
            )}
          </span>
          <ChevronRight className="h-3 w-3" />
          <span className={cn(step === 'audience' && 'font-medium text-foreground')}>
            <Trans>2 Who uses it</Trans>
          </span>
          {step === 'setup' && (
            <>
              <ChevronRight className="h-3 w-3" />
              <span className="font-medium text-foreground">
                <Trans>Settings</Trans>
              </span>
            </>
          )}
        </div>

        {step === 'machine' ? (
          <div className="flex flex-col gap-4" data-testid="new-deployment-machine">
            {providersLoading ? (
              <p className="text-xs text-muted-foreground" data-testid="new-deployment-providers-loading">
                <Trans>Loading cloud machines…</Trans>
              </p>
            ) : billings.length === 0 ? (
              <p className="text-xs text-muted-foreground" data-testid="new-deployment-no-cloud">
                <Trans>Sign in to the hub to deploy to a cloud machine.</Trans>
              </p>
            ) : (
              <>
                <div className="flex items-center gap-3">
                  <Label className="w-14 text-xs text-muted-foreground">
                    <Trans>Billing</Trans>
                  </Label>
                  <div className="flex gap-1 rounded-md bg-muted p-1" role="radiogroup" aria-label={t`Billing`}>
                    {billings.map((b) => (
                      <button
                        key={b}
                        type="button"
                        role="radio"
                        aria-checked={shownBilling === b}
                        className={segment(shownBilling === b)}
                        onClick={() => {
                          setBilling(b);
                          setSize(null);
                          setRefused(null);
                        }}
                        data-testid={`new-deployment-billing-${b}`}
                      >
                        {b === 'hourly' ? <Trans>Hourly</Trans> : <Trans>Monthly</Trans>}
                      </button>
                    ))}
                  </div>
                </div>
                <div className="flex items-center gap-3">
                  <Label className="w-14 text-xs text-muted-foreground">
                    <Trans>Size</Trans>
                  </Label>
                  <div className="flex flex-1 gap-2" role="radiogroup" aria-label={t`Size`}>
                    {AGENT_MACHINE_SIZES.map((s) => (
                      <button
                        key={s}
                        type="button"
                        role="radio"
                        aria-checked={size === s}
                        className={cn(
                          'flex-1 rounded-md border py-2.5 text-sm transition-colors',
                          size === s ? 'border-primary bg-primary/5' : 'hover:bg-muted/60',
                        )}
                        onClick={() => {
                          setSize(s);
                          setRefused(null);
                        }}
                        data-testid={`new-deployment-size-${s}`}
                      >
                        {t(machineSizeName[s])}
                        <span className="block text-[11px] text-muted-foreground">
                          {MACHINE_SIZE_SPECS[shownBilling][s]}
                        </span>
                      </button>
                    ))}
                  </div>
                </div>
                <div className="text-center" data-testid="new-deployment-price">
                  {price ? (
                    <span className="text-xl font-semibold">{price}</span>
                  ) : (
                    <span className="text-xs text-muted-foreground">
                      <Trans>Pick a size to see the price</Trans>
                    </span>
                  )}
                </div>
                <p className="text-xs text-muted-foreground">
                  {shownBilling === 'hourly' ? (
                    <Trans>Pay only while it runs.</Trans>
                  ) : (
                    <Trans>Always on · billed once a month.</Trans>
                  )}
                </p>
              </>
            )}
          </div>
        ) : step === 'audience' ? (
          <div className="flex flex-col gap-4" data-testid="new-deployment-audience">
            {mainAgent && (
              <div className="hidden">
                <DeploySecretsLine
                  key={mainAgent.id}
                  agent={mainAgent}
                  onMissing={setSecretsMissing}
                  onMissingNames={setMissingNames}
                  covered={covered}
                />
              </div>
            )}
            <div className="flex gap-2" role="radiogroup" aria-label={t`Who uses it`}>
              {(
                [
                  ['me', t`Only me`, t`An agent for my personal use, like inbox-manager.`],
                  ['team', t`My team`, t`An agent for me and other team members, like a QA agent.`],
                ] as const
              ).map(([value, label, help]) => (
                <button
                  key={value}
                  type="button"
                  role="radio"
                  aria-checked={audience === value}
                  disabled={launching}
                  className={cn(
                    'flex flex-1 flex-col items-start gap-1 rounded-md border p-3 text-left transition-colors',
                    audience === value ? 'border-primary bg-primary/5' : 'hover:bg-muted/60',
                  )}
                  onClick={() => setAudience(value)}
                  data-testid={`new-deployment-audience-${value}`}
                >
                  <span className="text-sm font-medium">{label}</span>
                  <span className="text-xs text-muted-foreground">{help}</span>
                </button>
              ))}
            </div>
            <div className="flex items-center gap-4 text-xs">
              <button
                type="button"
                className="text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
                onClick={() => setStep('setup')}
                data-testid="new-deployment-open-settings"
              >
                <Trans>Settings</Trans>
              </button>
              <button
                type="button"
                className="flex items-center gap-1.5 text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
                onClick={() => {
                  setSetupTab('values');
                  setStep('setup');
                }}
                data-testid="new-deployment-open-environment"
              >
                <Trans>Environment</Trans>
                {requiredLeft > 0 ? (
                  <span
                    className="rounded-full bg-red-500 px-1.5 text-[11px] font-semibold leading-[18px] text-white"
                    data-testid="new-deployment-environment-required"
                  >
                    {requiredLeft}
                  </span>
                ) : optionalLeft > 0 ? (
                  <span
                    className="rounded-full bg-blue-500 px-1.5 text-[11px] font-semibold leading-[18px] text-white"
                    data-testid="new-deployment-environment-optional"
                  >
                    {optionalLeft}
                  </span>
                ) : null}
              </button>
            </div>
          </div>
        ) : (
          machine && (
            <div className="flex flex-col gap-3" data-testid="new-deployment-details">
              <SetupTabs value={setupTab} onChange={setSetupTab} ready={ready} />
              <div
                className={cn('flex flex-col gap-3', setupTab !== 'agent' && 'hidden')}
                data-testid="new-deployment-tab-agent"
              >
                <div className="flex flex-wrap items-center gap-2">
                  <Label htmlFor="new-deployment-main-agent" className="text-xs">
                    <Trans>Main agent</Trans>
                  </Label>
                  <Select
                    value={mainAgentId ?? NO_AGENT}
                    disabled={launching}
                    onValueChange={(next) => {
                      setMainChoice(next);
                      setRefused(null);
                    }}
                  >
                    <SelectTrigger
                      id="new-deployment-main-agent"
                      className="h-8 w-56 text-xs"
                      data-testid="new-deployment-main-agent"
                    >
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value={NO_AGENT} className="text-xs">
                        <Trans>No agent</Trans>
                      </SelectItem>
                      {agents.map((a) => (
                        <SelectItem key={a.id} value={`${Agent.type}-${a.id}`} className="text-xs">
                          {a.name}
                          {`${Agent.type}-${a.id}` === recommended ? ` · ${t`recommended`}` : ''}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  <span className="basis-full text-xs text-muted-foreground">
                    <Trans>The agent that answers every call on this machine.</Trans>
                  </span>
                </div>
                {mainAgentId && (
                  <AgentModeFields
                    value={agentMode}
                    onChange={setAgentMode}
                    disabled={launching}
                    sendsEmail={sendsEmail}
                    hideMode
                  />
                )}
                <TokenAllocationField
                  project={project}
                  mainAgent={mainAgent}
                  environment={environment}
                  provider={machine.provider}
                  deploymentId={null}
                  identity={mainAgentId ? 'deployment' : undefined}
                  value={tokenAllocation}
                  onChange={setTokenAllocation}
                  disabled={launching}
                />
              </div>
              <div
                className={cn('flex flex-col gap-3', setupTab !== 'code' && 'hidden')}
                data-testid="new-deployment-tab-code"
              >
                <div className="flex flex-wrap items-center gap-2" data-testid="new-deployment-source">
                  <Label htmlFor="new-deployment-source-kind" className="text-xs">
                    <Trans>Source</Trans>
                  </Label>
                  <Select
                    value={sourceKind}
                    disabled={launching}
                    onValueChange={(next) => setSourceKind(next as DeploymentSourceKind)}
                  >
                    <SelectTrigger
                      id="new-deployment-source-kind"
                      className="h-8 w-28 text-xs"
                      data-testid="new-deployment-source-kind"
                    >
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {SOURCE_KINDS.map((kind) => (
                        <SelectItem key={kind} value={kind} className="text-xs">
                          {kind === 'commit' ? t`Commit` : kind === 'tag' ? t`Tag` : t`Release`}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                  <Input
                    className="h-8 w-44 font-mono text-xs"
                    value={sourceRef}
                    placeholder={sourceKind === 'commit' ? headCommit.slice(0, 12) || 'HEAD' : ''}
                    aria-label={t`Source`}
                    disabled={launching}
                    onChange={(e) => setSourceRef(e.target.value)}
                    data-testid="new-deployment-source-ref"
                  />
                </div>
                <AgentDeployChecklist project={project} agent={mainAgent} onReadinessChange={setReady} />
              </div>
              <div
                className={cn('flex flex-col gap-3', setupTab !== 'values' && 'hidden')}
                data-testid="new-deployment-tab-values"
              >
                {mainAgent && (
                  <DeploySecretsLine
                    key={mainAgent.id}
                    agent={mainAgent}
                    onMissing={setSecretsMissing}
                    onMissingNames={setMissingNames}
                    covered={covered}
                  />
                )}
                <div className="flex flex-wrap items-center gap-2">
                  <Label htmlFor="new-deployment-environment" className="text-xs">
                    <Trans>Environment</Trans>
                  </Label>
                  <Select
                    value={namingEnvironment ? OTHER_ENVIRONMENT : environment}
                    disabled={launching}
                    onValueChange={chooseEnvironment}
                  >
                    <SelectTrigger
                      id="new-deployment-environment"
                      className="h-8 w-40 font-mono text-xs"
                      data-testid="new-deployment-environment"
                    >
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      {[...new Set([...environments, environment])].map((name) => (
                        <SelectItem key={name} value={name} className="font-mono text-xs">
                          {name}
                        </SelectItem>
                      ))}
                      <SelectItem value={OTHER_ENVIRONMENT} className="text-xs">
                        <Trans>Another name…</Trans>
                      </SelectItem>
                    </SelectContent>
                  </Select>
                  {namingEnvironment && (
                    <Input
                      className="h-8 w-32 font-mono text-xs"
                      value={environment}
                      disabled={launching}
                      onChange={(e) => {
                        setEnvironment(e.target.value.trim().toLowerCase());
                        setRefused(null);
                      }}
                      aria-invalid={!environmentValid}
                      data-testid="new-deployment-environment-name"
                    />
                  )}
                  <span className="basis-full text-xs text-muted-foreground">
                    {environmentValid ? (
                      <Trans>
                        Which set of values the machine reads. It joins the hub you are signed in to either way.
                      </Trans>
                    ) : (
                      <Trans>Lowercase letters, digits, - and _ (not development).</Trans>
                    )}
                  </span>
                </div>
                {!refused && (
                  <DeploymentEnvironmentTable
                    rows={rows}
                    typed={typed}
                    refs={refs}
                    madeAtLaunch={madeAtLaunch}
                    onOwnKey={(variable) => setOwnKeys((prev) => [...prev, variable])}
                    onHubKey={(variable) => setOwnKeys((prev) => prev.filter((v) => v !== variable))}
                    projectId={project.id}
                    disabled={launching}
                    onTyped={(name, value) => setTyped((prev) => ({ ...prev, [name]: value }))}
                    onRef={(name, ref) =>
                      setRefs((prev) => {
                        const rest = Object.fromEntries(Object.entries(prev).filter(([k]) => k !== name));
                        return ref ? { ...rest, [name]: ref } : rest;
                      })
                    }
                  />
                )}
                {refused && (
                  <DeploymentSecretsGate
                    project={project}
                    deployment={refused.deployment}
                    readiness={refused.readiness}
                    onChange={(readiness) => setRefused({ ...refused, readiness })}
                  />
                )}
              </div>
            </div>
          )
        )}

        <DialogFooter className="items-center gap-2 border-t pt-3">
          {step === 'audience' ? (
            <>
              <Button
                variant="ghost"
                disabled={launching}
                onClick={() => setStep('machine')}
                data-testid="new-deployment-back"
              >
                <ChevronLeft className="me-1.5 h-4 w-4" />
                <Trans>Back</Trans>
              </Button>
              <Button
                disabled={blocked || requiredLeft > 0}
                title={requiredLeft > 0 ? t`Set the required values first — open Environment.` : undefined}
                onClick={() => void launch()}
                data-testid="new-deployment-launch"
              >
                {launching ? (
                  <Loader2 className="me-1.5 h-4 w-4 animate-spin" />
                ) : (
                  <Rocket className="me-1.5 h-4 w-4" />
                )}
                <Trans>Launch</Trans>
              </Button>
            </>
          ) : step === 'machine' ? (
            <Button disabled={!size} onClick={() => setStep('audience')} data-testid="new-deployment-next">
              <Trans>Next</Trans>
              <ChevronRight className="ms-1.5 h-4 w-4" />
            </Button>
          ) : (
            <>
              {launching && !privately ? (
                <span className="me-auto text-xs text-muted-foreground" data-testid="new-deployment-starting">
                  {/* A monthly machine is a full VM: creating and enrolling it takes longer than a sandbox. */}
                  {shownBilling === 'monthly' ? (
                    <Trans>Starting a machine — this takes a couple of minutes.</Trans>
                  ) : (
                    <Trans>Starting a machine — this takes a minute.</Trans>
                  )}
                </span>
              ) : ready === false ? (
                <span className="me-auto text-xs text-muted-foreground" data-testid="new-deployment-blocked">
                  <Trans>Finish the setup above first.</Trans>
                </span>
              ) : allocationProblem ? (
                <span className="me-auto text-xs text-destructive" data-testid="new-deployment-allocation-blocked">
                  <Trans>The token allocation cannot work — see Agent.</Trans>
                </span>
              ) : mainAgent && secretsMissing > 0 ? (
                <span className="me-auto text-xs text-muted-foreground" data-testid="new-deployment-secrets-missing">
                  {secretsMissing === 1
                    ? t`1 credential missing — it can be set later on the Env tab.`
                    : t`${secretsMissing} credentials missing — they can be set later on the Env tab.`}
                </span>
              ) : null}
              <Button
                variant="ghost"
                disabled={launching}
                onClick={() => setStep('audience')}
                data-testid="new-deployment-back"
              >
                <ChevronLeft className="me-1.5 h-4 w-4" />
                <Trans>Back</Trans>
              </Button>
              <Button disabled={blocked} onClick={() => void launch()} data-testid="new-deployment-launch">
                {launching ? (
                  <Loader2 className="me-1.5 h-4 w-4 animate-spin" />
                ) : (
                  <Rocket className="me-1.5 h-4 w-4" />
                )}
                {mainAgent && secretsMissing > 0 ? <Trans>Launch anyway</Trans> : <Trans>Launch</Trans>}
              </Button>
            </>
          )}
        </DialogFooter>
      </DialogContent>
      <MoveDeploymentDialog
        agentName={mainAgent?.name ?? ''}
        move={asking}
        onClose={() => setAsking(null)}
        onConfirm={(move) => void launch(move)}
      />
    </Dialog>
  );
}

type DeployActivity = Pick<ActivityProgressSpec, 'path' | 'subject_entity'>;

type SetupTab = 'agent' | 'code' | 'values';

/** The Setup step's topics: who answers (Agent), what runs (Code, with the checklist before a deploy), what it needs
 *  (Values — environment variables only). Code wears a ✓ once the checklist is ready. */
function SetupTabs({
  value,
  onChange,
  ready,
}: {
  value: SetupTab;
  onChange: (next: SetupTab) => void;
  ready: boolean | null;
}) {
  const { t } = useLingui();
  const tabs: [SetupTab, string][] = [
    ['agent', t`Agent`],
    ['code', t`Code`],
    ['values', t`Values`],
  ];
  return (
    <div className="inline-flex gap-0.5 self-start rounded-md border border-border bg-muted/40 p-0.5" role="tablist">
      {tabs.map(([tab, label]) => (
        <button
          key={tab}
          type="button"
          role="tab"
          aria-selected={value === tab}
          onClick={() => onChange(tab)}
          className={cn(
            'flex h-7 items-center gap-1 rounded-sm px-3 text-xs transition-colors',
            value === tab
              ? 'bg-accent text-primary ring-1 ring-primary/40'
              : 'text-muted-foreground hover:text-foreground',
          )}
          data-testid={`new-deployment-tab-${tab}-button`}
        >
          {label}
          {tab === 'code' && ready === true && <span className="text-green-500">✓</span>}
        </button>
      ))}
    </div>
  );
}
