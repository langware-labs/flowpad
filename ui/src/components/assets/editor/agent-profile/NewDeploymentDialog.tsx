import { SEGMENTED_ACTIVE } from '@src/components/ui/segmented';
import {
  Agent,
  ComputeNodeSize,
  QueryRequest,
  ComputeProviderType,
  type AgentRequirement,
  type AgentTokenAllocation,
  type CloudDeployProvider,
  type DeploymentSourceKind,
  type Project,
  dataContext,
} from '@sdk';
import { Trans, useLingui } from '@lingui/react/macro';
import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { ChevronLeft, ChevronRight, Loader2, Rocket } from 'lucide-react';

import { errorMessage } from '@src/lib/error-message';
import { cn } from '@src/lib/utils';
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

import { AgentDeployChecklist, LaunchCommits, type PendingWork } from './AgentDeployChecklist';
import { DeployProgress } from './DeployProgress';
import { DeploymentSecretsGate, DeploySecretsLine } from './DeploymentSecretsGate';
import {
  DeploymentEnvironmentTable,
  envRows,
  referencedValues,
  type EnvRef,
  type EnvRow,
  useHubMakesCloudKey,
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

/** The dialog's steps: the machine, who uses it, then the Settings it opens. */
enum DeployStep {
  Machine = 'machine',
  Audience = 'audience',
  Setup = 'setup',
}

/** The Settings step by topic. */
enum SetupTab {
  Agent = 'agent',
  Code = 'code',
  Values = 'values',
}

/** Who uses it: one machine for its owner alone (no outside channels), or one machine everyone reaches. */
enum Audience {
  Me = 'me',
  Team = 'team',
}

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
  // `undefined`: not chosen yet — the preset, else the project's recommendation, once read, else its only agent.
  const [mainChoice, setMainChoice] = useState<string | undefined>(
    presetMainAgentId ? `${Agent.type}-${presetMainAgentId}` : undefined,
  );
  const [recommended, setRecommended] = useState<string | null>(null);
  const onlyAgent = agents.length === 1 ? `${Agent.type}-${agents[0].id}` : null;
  const mainAgentId =
    mainChoice === undefined ? (recommended ?? onlyAgent) : mainChoice === NO_AGENT ? null : mainChoice;
  const mainAgent = agents.find((a) => `${Agent.type}-${a.id}` === mainAgentId) ?? null;
  const [sourceKind, setSourceKind] = useState<DeploymentSourceKind>('commit');
  const [sourceRef, setSourceRef] = useState('');
  const [headCommit, setHeadCommit] = useState('');
  const [step, setStep] = useState<DeployStep>(DeployStep.Machine);
  const [audience, setAudience] = useState<Audience>(Audience.Team);
  const [billing, setBilling] = useState<MachineBilling>('hourly');
  const [size, setSize] = useState<ComputeNodeSize>(ComputeNodeSize.SMALL);
  const [launching, setLaunching] = useState(false);
  // Why the last Launch failed, shown beside Launch (a failure is not a notification).
  const [launchError, setLaunchError] = useState<string | null>(null);
  // A taken-on deploy keeps the dialog open: its steps (screen 15) until the machine is placed, or Hide.
  const [ended, setEnded] = useState<DeployEnd | null>(null);
  // Taken on: what the dialog shows from then on — the deploy's steps when it reports them, else that it started.
  // `attempt` tells a retry's steps from the failed run's.
  const [progress, setProgress] = useState<{
    activity?: DeployActivity;
    deploymentId?: string;
    attempt: number;
  } | null>(null);
  // Tri-state from the checklist, mounted on both "Who uses it" and Settings: `null` (still checking) never
  // disables Launch.
  const [ready, setReady] = useState<boolean | null>(null);
  // What Launch commits and pushes first, in a git checkout.
  const [pending, setPending] = useState<PendingWork | null>(null);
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
  const [setupTab, setSetupTab] = useState<SetupTab>(SetupTab.Agent);
  // The deploy reports on its project, and its first steps run inside the request: watch from Launch, not from the answer.
  useWatch(project.typeId, launching || !!progress);
  const allocationProblem = useTokenAllocationProblem(tokenAllocation);
  // The Environment link's counter: red while a required value is missing (and then it hides blue), else blue for
  // optional values nobody has set yet. A value typed or named in the table counts as set.
  const rows = useMemo(() => envRows(needs), [needs]);
  const hubMakesKey = useHubMakesCloudKey();
  const madeAtLaunch = (row: EnvRow) =>
    row.hubMade && hubMakesKey && !ownKeys.includes(row.variable) && !typed[row.variable] && !refs[row.variable];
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
    setSetupTab(SetupTab.Values);
    setStep(DeployStep.Setup);
  }, [refused]);
  // The hub publishes which providers a deployment may use; only their billings are offered.
  const { providers, isLoading: providersLoading } = useDeployProviders();
  const billings = BILLINGS.filter((b) => providers.includes(BILLING_PROVIDER[b]));
  const shownBilling = billings.includes(billing) ? billing : (billings[0] ?? billing);
  const machine = { provider: BILLING_PROVIDER[shownBilling], size };
  const cloud = step !== DeployStep.Machine;
  const price = MACHINE_SIZE_PRICE[shownBilling][size];

  useEffect(() => {
    if (!cloud) return;
    let alive = true;
    // Neither answer is needed to deploy: without them the defaults above stand.
    void project
      .deployDefaults()
      .then((defaults) => {
        if (!alive) return;
        // The hub answers with just these two; a reply missing either leaves the dialog's own defaults.
        if (Array.isArray(defaults?.environments)) setEnvironments(defaults.environments);
        if (defaults?.environment) setEnvironment((current) => (environmentChosen ? current : defaults.environment));
        setRecommended(defaults?.main_agent_id ?? null);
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
    setLaunchError(null);
    try {
      const moving = confirmed?.deploymentId ?? (progress || movingId === refused?.deployment.id ? movingId : null);
      if (!moving && !progress && mainAgent) {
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
        // With a commit to make first, the HEAD read here is not the one that deploys: the backend names its own.
        sourceRef: sourceRef.trim() || (sourceKind === 'commit' && !pending ? headCommit || null : null),
        commitChanges: !!pending || undefined,
        mainAgentId,
        deploymentId: moving ?? refused?.deployment.id ?? progress?.deploymentId,
        confirmMove: moving ? true : undefined,
        values: typedValues(needs, typed),
        references: referencedValues(rows, refs),
        monitorKey: rows.some(madeAtLaunch) || undefined,
        ...(mainAgentId
          ? {
              identity: 'deployment' as const,
              agentMode: agentMode.mode,
              channels: audience === Audience.Me ? [] : agentMode.channels,
              idlePauseSeconds: agentMode.idleSeconds,
            }
          : {}),
      });
      // Taken on: the machine is placed in the background, after this answer — the dialog says so (status is not
      // a notification), with its steps when the deploy reports them.
      setEnded(null);
      setProgress((last) => ({
        activity: data.activity ?? undefined,
        deploymentId: data.deployment?.id ?? data.deployment_id,
        attempt: (last?.attempt ?? 0) + 1,
      }));
    } catch (e) {
      // A retry refused before it was taken on: its reason is said beside Launch, where it can be fixed.
      setProgress(null);
      setEnded(null);
      // The refusal names the planned placement and what it lacks; its fixes go there.
      const notReady = notReadyOf(e);
      if (notReady) {
        setRefused(notReady);
        return;
      }
      setLaunchError(errorMessage(e, t`Launch failed.`));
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

  const openSetup = (tab: SetupTab) => {
    setSetupTab(tab);
    setStep(DeployStep.Setup);
  };

  // One Launch on both steps: a missing required value never stops it — it says "Launch anyway" (whenever the
  // Environment counter is red) and is set later.
  const launchButton = (
    <Button disabled={blocked} onClick={() => void launch()} data-testid="new-deployment-launch">
      {launching ? <Loader2 className="me-1.5 h-4 w-4 animate-spin" /> : <Rocket className="me-1.5 h-4 w-4" />}
      {requiredLeft > 0 || (mainAgent && secretsMissing > 0) ? <Trans>Launch anyway</Trans> : <Trans>Launch</Trans>}
    </Button>
  );

  // Beside Launch on both steps: why it is blocked, or what it goes without. On "Who uses it" a fix that lives in
  // Settings is a link to its tab.
  const onAudience = step === DeployStep.Audience;
  const fixLink = (tab: SetupTab, testId: string, text: ReactNode, tone: string) =>
    onAudience ? (
      <button
        type="button"
        className={cn('me-auto text-start text-xs underline-offset-2 hover:underline', tone)}
        onClick={() => openSetup(tab)}
        data-testid={testId}
      >
        {text}
      </button>
    ) : (
      <span className={cn('me-auto text-xs', tone)} data-testid={testId}>
        {text}
      </span>
    );
  const missingNote = launching ? (
    <span className="me-auto text-xs text-muted-foreground" data-testid="new-deployment-starting">
      {/* A monthly machine is a full VM: creating and enrolling it takes longer than a sandbox. */}
      {shownBilling === 'monthly' ? (
        <Trans>Starting a machine — this takes a couple of minutes.</Trans>
      ) : (
        <Trans>Starting a machine — this takes a minute.</Trans>
      )}
    </span>
  ) : launchError ? (
    <span className="me-auto text-xs text-destructive" data-testid="new-deployment-launch-error">
      <Trans>Could not launch: {launchError}</Trans>
    </span>
  ) : ready === false ? (
    fixLink(
      SetupTab.Code,
      'new-deployment-blocked',
      onAudience ? (
        <Trans>Finish the setup in Settings › Code first.</Trans>
      ) : (
        <Trans>Finish the setup above first.</Trans>
      ),
      'text-muted-foreground',
    )
  ) : allocationProblem ? (
    fixLink(
      SetupTab.Agent,
      'new-deployment-allocation-blocked',
      <Trans>The token allocation cannot work — see Agent.</Trans>,
      'text-destructive',
    )
  ) : mainAgent && secretsMissing > 0 ? (
    fixLink(
      SetupTab.Values,
      'new-deployment-secrets-missing',
      secretsMissing === 1
        ? t`1 credential missing — it can be set later in the agent's Settings.`
        : t`${secretsMissing} credentials missing — they can be set later in the agent's Settings.`,
      'text-muted-foreground',
    )
  ) : requiredLeft > 0 ? (
    fixLink(
      SetupTab.Values,
      'new-deployment-values-missing',
      requiredLeft === 1
        ? t`1 required value missing — it can be set later in the agent's Settings.`
        : t`${requiredLeft} required values missing — they can be set later in the agent's Settings.`,
      'text-muted-foreground',
    )
  ) : null;
  const launchNote = (
    <div className="me-auto flex flex-col items-start gap-1">
      {project.remote !== true && dataContext.caps.localFiles && ready !== false && !launching && (
        <span className="text-xs text-muted-foreground" data-testid="new-deployment-links">
          <Trans>Launch also links this project to Flowpad cloud.</Trans>
        </span>
      )}
      {/* The Code tab says it itself, above the files. */}
      {pending &&
        !launching &&
        (onAudience || setupTab !== SetupTab.Code) &&
        fixLink(SetupTab.Code, 'new-deployment-commits', <LaunchCommits pending={pending} />, 'text-muted-foreground')}
      {missingNote}
    </div>
  );

  const finish = () => {
    const id = progress?.deploymentId;
    setProgress(null);
    setEnded(null);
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
          <p className="text-sm font-medium" data-testid="new-deployment-launched">
            <Trans>Launching {mainAgent?.displayName ?? project.name}…</Trans>
          </p>
          {progress.activity ? (
            <DeployProgress
              key={progress.attempt}
              activity={progress.activity}
              onEnded={(completed) => setEnded(completed ? DeployEnd.Completed : DeployEnd.Failed)}
            />
          ) : (
            <p className="text-xs text-muted-foreground" data-testid="new-deployment-background">
              <Trans>The deployment started and keeps running in the background.</Trans>
            </p>
          )}
          <DialogFooter className="border-t pt-3">
            <Button variant="outline" disabled={launching} onClick={finish} data-testid="new-deployment-hide">
              {ended || !progress.activity ? <Trans>Done</Trans> : <Trans>Hide</Trans>}
            </Button>
            {ended === DeployEnd.Failed && (
              // The same deploy, on the placement the failed one made, with the same choices.
              <Button disabled={launching} onClick={() => void launch()} data-testid="new-deployment-retry">
                {launching && <Loader2 className="me-1.5 h-4 w-4 animate-spin" />}
                <Trans>Try again</Trans>
              </Button>
            )}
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
          <span className={cn(step === DeployStep.Machine && 'font-medium text-foreground')}>
            {step === DeployStep.Setup ? (
              <Trans>
                1 Machine · {t(machineSizeName[size])} · {price}
              </Trans>
            ) : (
              <Trans>1 Machine</Trans>
            )}
          </span>
          <ChevronRight className="h-3 w-3" />
          <span className={cn(step === DeployStep.Audience && 'font-medium text-foreground')}>
            <Trans>2 Who uses it</Trans>
          </span>
          {step === DeployStep.Setup && (
            <>
              <ChevronRight className="h-3 w-3" />
              <span className="font-medium text-foreground">
                <Trans>Settings</Trans>
              </span>
            </>
          )}
        </div>

        {step === DeployStep.Machine ? (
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
                  <span className="text-xl font-semibold">{price}</span>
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
        ) : step === DeployStep.Audience ? (
          <div className="flex flex-col gap-4" data-testid="new-deployment-audience">
            <div className="flex gap-2" role="radiogroup" aria-label={t`Who uses it`}>
              {(
                [
                  [Audience.Me, t`Only me`, t`An agent for my personal use, like a daily-brief agent.`],
                  [Audience.Team, t`My team`, t`An agent for me and other team members, like a QA agent.`],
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
                onClick={() => setStep(DeployStep.Setup)}
                data-testid="new-deployment-open-settings"
              >
                <Trans>Settings</Trans>
              </button>
              <button
                type="button"
                className="flex items-center gap-1.5 text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
                onClick={() => openSetup(SetupTab.Values)}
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
        ) : null}
        {/* Settings stay mounted from "Who uses it" on (hidden there): the checklist and the Secrets line report
            what Launch needs on whichever step the person is. */}
        {step !== DeployStep.Machine && (
          <div className={cn('flex flex-col gap-3', onAudience && 'hidden')} data-testid="new-deployment-details">
            <SetupTabs value={setupTab} onChange={setSetupTab} ready={ready} />
            <div
              className={cn('flex flex-col gap-3', setupTab !== SetupTab.Agent && 'hidden')}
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
                  channelsOff={audience === Audience.Me}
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
              className={cn('flex flex-col gap-3', setupTab !== SetupTab.Code && 'hidden')}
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
              <AgentDeployChecklist agent={mainAgent} onReadinessChange={setReady} onPendingChange={setPending} />
            </div>
            <div
              className={cn('flex flex-col gap-3', setupTab !== SetupTab.Values && 'hidden')}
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
                  canMakeKey={hubMakesKey}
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
        )}

        <DialogFooter className="items-center gap-2 border-t pt-3">
          {step === DeployStep.Audience ? (
            <>
              {launchNote}
              <Button
                variant="ghost"
                disabled={launching}
                onClick={() => setStep(DeployStep.Machine)}
                data-testid="new-deployment-back"
              >
                <ChevronLeft className="me-1.5 h-4 w-4" />
                <Trans>Back</Trans>
              </Button>
              {launchButton}
            </>
          ) : step === DeployStep.Machine ? (
            <Button
              disabled={billings.length === 0}
              onClick={() => setStep(DeployStep.Audience)}
              data-testid="new-deployment-next"
            >
              <Trans>Next</Trans>
              <ChevronRight className="ms-1.5 h-4 w-4" />
            </Button>
          ) : (
            <>
              {launchNote}
              <Button
                variant="ghost"
                disabled={launching}
                onClick={() => setStep(DeployStep.Audience)}
                data-testid="new-deployment-back"
              >
                <ChevronLeft className="me-1.5 h-4 w-4" />
                <Trans>Back</Trans>
              </Button>
              {launchButton}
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

/** How a taken-on deploy ended. */
enum DeployEnd {
  Completed = 'completed',
  Failed = 'failed',
}

type DeployActivity = Pick<ActivityProgressSpec, 'path' | 'subject_entity'>;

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
    [SetupTab.Agent, t`Agent`],
    [SetupTab.Code, t`Code`],
    [SetupTab.Values, t`Values`],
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
              ? SEGMENTED_ACTIVE
              : 'text-muted-foreground hover:text-foreground',
          )}
          data-testid={`new-deployment-tab-${tab}-button`}
        >
          {label}
          {tab === SetupTab.Code && ready === true && <span className="text-green-500">✓</span>}
        </button>
      ))}
    </div>
  );
}
