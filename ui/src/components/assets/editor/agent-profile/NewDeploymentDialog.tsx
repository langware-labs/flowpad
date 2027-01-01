import { SEGMENTED_ACTIVE } from '@src/components/ui/segmented';
import {
  AGENT_CHANNELS,
  Agent,
  AgentMode,
  ComputeNodeSize,
  LLM_MODEL_SIZES,
  QueryRequest,
  ComputeProviderType,
  type AgentChannel,
  type AgentTokenAllocation,
  type CloudDeployProvider,
  type DeploymentSourceKind,
  type Project,
  dataContext,
} from '@sdk';
import { Trans, useLingui } from '@lingui/react/macro';
import { useEffect, useMemo, useState, type ReactNode } from 'react';
import { ChevronLeft, ChevronRight, Loader2, Rocket } from 'lucide-react';

import { withVersionChoice } from '@src/components/version-choice/version-choice';
import { errorMessage } from '@src/lib/error-message';
import { cn } from '@src/lib/utils';
import { Button } from '@src/components/ui/button';
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@src/components/ui/dialog';
import { Input } from '@src/components/ui/input';
import { Label } from '@src/components/ui/label';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@src/components/ui/select';
import { useDeployProviders } from '@src/hooks/use-deploy-providers';
import { useEntitiesQuery } from '@src/hooks/entity-hooks';
import { fundingSources } from '@src/components/llm-endpoints/funding-sources';
import { endpointTypeId } from '@src/components/llm-endpoints/llm-endpoints-pointer';
import { useLlmEndpoints } from '@src/components/llm-endpoints/use-llm-endpoints';
import { normalizeVibeModelTier } from '@src/pages/flow-page/vibe-model-select';

import { AgentModeFields } from './AgentModeFields';
import { AutoPauseField, DEFAULT_IDLE_SECONDS } from './AutoPauseField';
import type { ActivityProgressSpec } from '@sdk/activity';
import { useWatch } from '@sdk/react/hooks';

import { DEFAULT_CAP_USD } from './agent-public-access';
import { useAgentSecrets } from './use-agent-secrets';
import { useCurrentDeployment } from './use-current-deployment';
import { useEnvironmentNeeds } from './use-environment-needs';
import { AgentDeployChecklist, LaunchAlso, type PendingWork } from './AgentDeployChecklist';
import { DeployProgress } from './DeployProgress';
import { DeploymentSecretsGate } from './DeploymentSecretsGate';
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

/** What a person's own budget runs when the agent names no size: the source's medium one. */
const DEFAULT_PERSON_MODEL = 'md';

/** The size a person's own budget runs. Never another name: that pins the budget to it, and the hub refuses one its
 *  source does not list. */
const personModel = (agentModel: Agent['model']) =>
  LLM_MODEL_SIZES.find((size) => size === normalizeVibeModelTier(agentModel)) ?? DEFAULT_PERSON_MODEL;

/** The pick-list row for "no main agent" — a web-only deployment. */
const NO_AGENT = '__none__';
const SOURCE_KINDS: DeploymentSourceKind[] = ['commit', 'tag', 'release'];

interface NewDeploymentDialogProps {
  /** The project being deployed — the whole of it, at one source. */
  project: Project;
  /** An agent id to preset as the main agent; else the project's recommendation. */
  presetMainAgentId?: string | null;
  /** Opened from that agent's own page: the agent's settings stay there, with no Settings link here. */
  fromAgent?: boolean;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** The launch is on its way: what follows ends in `onLaunched`, or in an error said here. */
  onLaunching?: () => void;
  /** Called with the new deployment's id and its main agent once launched. */
  onLaunched: (deploymentId?: string, mainAgent?: Agent | null) => void | Promise<void>;
}

/**
 * Publish a project to a cloud machine, in two steps: (1) how it bills, its size and when it pauses, with the price;
 * (2) who uses it: Shared (one machine for all) or Private (each person's own) and, with several agents, which one is
 * the main agent (the project's recommendation unless changed, or none). What else it needs — its source (a commit —
 * the project's HEAD by default — a tag or a release), environment, values and tokens — has a default and is one link
 * away. Running on this computer is the project's own switch.
 */
export function NewDeploymentDialog({
  project,
  presetMainAgentId,
  fromAgent = false,
  open,
  onOpenChange,
  onLaunching,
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
  const [billing, setBilling] = useState<MachineBilling>('hourly');
  const [size, setSize] = useState<ComputeNodeSize>(ComputeNodeSize.SMALL);
  // `undefined`, here and for the channels and the budget: not touched, so the deployment this goes on with keeps its own.
  const [chosenIdle, setIdleSeconds] = useState<number | undefined>(undefined);
  const [launching, setLaunching] = useState(false);
  // Why the last Launch failed, shown beside Launch (a failure is not a notification).
  const [launchError, setLaunchError] = useState<string | null>(null);
  // A taken-on deploy keeps the dialog open: its steps (screen 15) until the machine is placed, or Hide.
  const [failed, setFailed] = useState(false);
  // What a finished deploy left to say (a channel that stayed behind): read here before the dialog closes.
  const [note, setNote] = useState<string | null>(null);
  // Taken on by this computer: what the dialog shows from then on is the deploy's steps.
  // `attempt` tells a retry's steps from the failed run's.
  const [progress, setProgress] = useState<{
    activity: DeployActivity;
    deploymentId?: string;
    attempt: number;
  } | null>(null);
  // Tri-state from the checklist, mounted on both "Who uses it" and Settings: `null` (still checking) never
  // disables Launch.
  const [ready, setReady] = useState<boolean | null>(null);
  // What Launch commits and pushes first, in a git checkout.
  const [pending, setPending] = useState<PendingWork | null>(null);
  const [environment, setEnvironment] = useState(DEFAULT_CLOUD_ENVIRONMENT);
  const [environments, setEnvironments] = useState([DEFAULT_CLOUD_ENVIRONMENT]);
  const [environmentChosen, setEnvironmentChosen] = useState(false);
  const [namingEnvironment, setNamingEnvironment] = useState(false);
  // Typed here, sent with Launch: nothing is stored, and no row exists, until then. Blank keeps what is there.
  const [typed, setTyped] = useState<Record<string, string>>({});
  // Named in the Environment table by where they live (a vault key): read at Launch, never typed here.
  const [refs, setRefs] = useState<Record<string, EnvRef>>({});
  const [ownKeys, setOwnKeys] = useState<string[]>([]);
  // The hub publishes which providers a deployment may use; only their billings are offered.
  const { providers, isLoading: providersLoading } = useDeployProviders();
  const billings = BILLINGS.filter((b) => providers.includes(BILLING_PROVIDER[b]));
  const shownBilling = billings.includes(billing) ? billing : (billings[0] ?? billing);
  const machine = { provider: BILLING_PROVIDER[shownBilling], size };
  const price = MACHINE_SIZE_PRICE[shownBilling][size];
  const [mode, setMode] = useState(AgentMode.Shared);
  const [chosenChannels, setChannels] = useState<AgentChannel[] | undefined>(undefined);
  // Private opens a machine per person, each on a budget of its own; there is no agent to be private without one.
  const isPrivate = mode === AgentMode.Private && !!mainAgentId;
  const { current, reading } = useCurrentDeployment(project, mainAgent?.id ?? null, {
    mode,
    provider: machine.provider,
    environment,
  });
  const channels = chosenChannels ?? AGENT_CHANNELS.filter((c) => current?.channels?.includes(c) ?? true);
  const idleSeconds = chosenIdle ?? current?.idle_pause_seconds ?? DEFAULT_IDLE_SECONDS;
  const { endpoints, isLoading: endpointsLoading } = useLlmEndpoints();
  const personSource = useMemo(() => fundingSources(endpoints)[0], [endpoints]);
  // `null`: unchecked — the deployed agent spends its owner's capped default. `undefined`: not touched — a private
  // one still gives each person a budget, or their machines would open with none.
  const [chosenAllocation, setTokenAllocation] = useState<AgentTokenAllocation | null | undefined>(undefined);
  const newPrivate = isPrivate && current === null;
  const tokenAllocation = useMemo<AgentTokenAllocation | null>(() => {
    if (chosenAllocation !== undefined) return chosenAllocation;
    if (!newPrivate || !personSource) return null;
    return {
      source: endpointTypeId(personSource.id),
      cost_usd_per_day: DEFAULT_CAP_USD,
      model: personModel(mainAgent?.model),
    };
  }, [chosenAllocation, newPrivate, personSource, mainAgent?.model]);
  // The Setup step by topic. Every section stays mounted — the checklist reports readiness for Launch
  // from whichever tab is showing — only the one in view is drawn.
  const [setupTab, setSetupTab] = useState<SetupTab>(SetupTab.Agent);
  // The deploy reports on its project, and its first steps run inside the request: watch from Launch, not from the answer.
  useWatch(project.typeId, launching || !!progress);
  const allocationProblem = useTokenAllocationProblem(tokenAllocation);
  // What the project holds goes to every machine of its agents: shown as such, never asked for again.
  const { rows: secrets, setNames: savedInProject } = useAgentSecrets(mainAgent);
  // What the agent needs on a machine, by name: said before Launch rather than only in its refusal.
  const cloud = step !== DeployStep.Machine;
  const { needs, signIns, signedIn, allShown, reload } = useEnvironmentNeeds(
    project,
    mainAgentId,
    cloud,
    savedInProject,
  );
  const rows = useMemo(() => envRows(needs), [needs]);
  const hubMakesKey = useHubMakesCloudKey();
  const madeAtLaunch = (row: EnvRow) =>
    row.hubMade && hubMakesKey && !ownKeys.includes(row.variable) && !typed[row.variable] && !refs[row.variable];
  const isSet = (variable: string) =>
    !!typed[variable] || !!refs[variable] || rows.some((r) => r.variable === variable && madeAtLaunch(r));
  const hasValue = (variable: string) => isSet(variable) || savedInProject.has(variable);
  // A credential completed here (typed, named, or made at launch) is no longer "missing".
  const covered = [...new Set(rows.map((r) => r.credential))].filter((name) => {
    const own = rows.filter((r) => r.credential === name);
    return own.some((r) => isSet(r.variable)) && own.every((r) => hasValue(r.variable));
  });
  const held = (secrets ?? []).filter((r) => r.status === 'set').map((r) => r.name);
  // The Environment link's counter: red while a required value or connection is missing (and then it hides blue), else
  // blue for optional ones nobody has set yet. A value typed or named in the table counts as set.
  const missingNames = (secrets ?? [])
    .map((r) => r.name)
    .filter((n) => !held.includes(n) && !covered.includes(n) && !signedIn.has(n));
  const unconnected = signIns.filter((s) => !s.connected);
  const unconnectedRequired = unconnected.filter((s) => !s.optional).length;
  const secretsMissing = missingNames.length + unconnectedRequired;
  const requiredLeft =
    unconnectedRequired +
    rows.filter(
      (r) => !r.optional && !hasValue(r.variable) && (r.kind === 'variable' || missingNames.includes(r.credential)),
    ).length;
  const optionalLeft =
    unconnected.length - unconnectedRequired + rows.filter((r) => r.optional && !hasValue(r.variable)).length;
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

  const chooseEnvironment = (next: string) => {
    setEnvironmentChosen(true);
    setRefused(null);
    setNamingEnvironment(next === OTHER_ENVIRONMENT);
    if (next !== OTHER_ENVIRONMENT) setEnvironment(next);
  };

  const finish = (id = progress?.deploymentId) => {
    setProgress(null);
    setFailed(false);
    setNote(null);
    onOpenChange(false);
    void onLaunched(id, mainAgent);
  };

  const deploy: Project['deploy'] = (args) => withVersionChoice(() => project.deploy(args));

  const launch = async (confirmed?: DeploymentMove) => {
    setLaunching(true);
    setLaunchError(null);
    try {
      const moving = confirmed?.deploymentId ?? (progress || movingId === refused?.deployment.id ? movingId : null);
      // A private one never takes the place of another deployment.
      if (!moving && !progress && mainAgent && !isPrivate) {
        const move = await findDeploymentMove(project, mainAgent.id, { provider: machine.provider });
        if (move) return setAsking(move);
      }
      setMovingId(moving);
      onLaunching?.();
      // The size travels with the deploy: writing it into a definition would dirty the checkout being deployed.
      const data = await deploy({
        environment,
        provider: machine.provider,
        // What was not touched is sent for a new deployment only: one that exists keeps what it has.
        tokenAllocation: chosenAllocation === undefined && !newPrivate ? undefined : tokenAllocation,
        machineSize: machine.size,
        // A monthly machine never pauses on its own.
        idlePauseSeconds: shownBilling === 'hourly' && (chosenIdle || current === null) ? idleSeconds : undefined,
        sourceKind,
        // With a commit to make first, the HEAD read here is not the one that deploys: the backend names its own.
        sourceRef: sourceRef.trim() || (sourceKind === 'commit' && !pending ? headCommit || null : null),
        commitChanges: !!pending || undefined,
        // Pressed with all it would be refused for on the screen: the refusal's list, or the Environment table.
        acceptMissing: refused || allShown ? true : undefined,
        mainAgentId,
        deploymentId: moving ?? refused?.deployment.id ?? progress?.deploymentId,
        confirmMove: moving ? true : undefined,
        values: typedValues(needs, typed),
        references: referencedValues(rows, refs),
        monitorKey: rows.some(madeAtLaunch) || undefined,
        ...(mainAgentId
          ? {
              identity: 'deployment' as const,
              agentMode: mode,
              channels: chosenChannels ?? (current === null && !moving ? channels : undefined),
            }
          : {}),
      });
      const deploymentId = data.deployment?.id ?? data.deployment_id;
      const activity = data.activity;
      // The hub answers once it is published. This computer answers when it takes it on, and reports the steps:
      // the dialog shows them until they end (status is not a notification).
      if (!activity) return finish(deploymentId);
      setFailed(false);
      setProgress((last) => ({ activity, deploymentId, attempt: (last?.attempt ?? 0) + 1 }));
    } catch (e) {
      // A retry refused before it was taken on: its reason is said beside Launch, where it can be fixed.
      setProgress(null);
      setFailed(false);
      // The refusal names the planned placement and what it lacks; its fixes go there.
      const notReady = notReadyOf(e);
      if (notReady) {
        setRefused(notReady);
        return;
      }
      setLaunchError(errorMessage(e, t`Publishing failed.`));
    } finally {
      setLaunching(false);
    }
  };

  const blocked =
    mainAgent?.enabled === false ||
    (sourceKind !== 'commit' && !sourceRef.trim()) ||
    launching ||
    !cloud ||
    billings.length === 0 ||
    (isPrivate && (endpointsLoading || reading)) ||
    ready === false ||
    !environmentValid ||
    !tokenAllocationComplete(tokenAllocation) ||
    !!allocationProblem;

  const segment = (on: boolean) =>
    cn(
      'flex-1 rounded px-3 py-1.5 text-sm transition-colors disabled:cursor-not-allowed disabled:opacity-50',
      on ? 'bg-background text-foreground shadow-sm' : 'text-muted-foreground hover:text-foreground',
    );

  const openSetup = (tab: SetupTab) => {
    setSetupTab(tab);
    setStep(DeployStep.Setup);
  };

  // One Publish on both steps: a missing required value never stops it — it says "Publish anyway" (whenever the
  // Environment counter is red) and is set later.
  const launchButton = (
    <Button disabled={blocked} onClick={() => void launch()} data-testid="new-deployment-launch">
      {launching ? <Loader2 className="me-1.5 h-4 w-4 animate-spin" /> : <Rocket className="me-1.5 h-4 w-4" />}
      {requiredLeft > 0 || (mainAgent && secretsMissing > 0) || refused?.readiness.ready === false ? (
        <Trans>Publish anyway</Trans>
      ) : (
        <Trans>Publish</Trans>
      )}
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
      {isPrivate ? (
        <Trans>Publishing…</Trans>
      ) : shownBilling === 'monthly' ? (
        <Trans>Starting a machine — this takes a couple of minutes.</Trans>
      ) : (
        <Trans>Starting a machine — this takes a minute.</Trans>
      )}
    </span>
  ) : launchError ? (
    <span className="me-auto text-xs text-destructive" data-testid="new-deployment-launch-error">
      <Trans>Could not publish: {launchError}</Trans>
    </span>
  ) : !providersLoading && billings.length === 0 ? (
    <span className="me-auto text-xs text-muted-foreground" data-testid="new-deployment-no-cloud">
      <Trans>Sign in to the hub to publish to a cloud machine.</Trans>
    </span>
  ) : ready === false ? (
    <span className="me-auto text-xs text-muted-foreground" data-testid="new-deployment-blocked">
      <Trans>Finish the setup above first.</Trans>
    </span>
  ) : allocationProblem ? (
    fixLink(
      SetupTab.Agent,
      'new-deployment-allocation-blocked',
      <Trans>The token allocation cannot work — see Agent.</Trans>,
      'text-destructive',
    )
  ) : isPrivate && !tokenAllocation && !endpointsLoading && (newPrivate || chosenAllocation === null) ? (
    <span className="me-auto text-xs text-muted-foreground" data-testid="new-deployment-person-unfunded">
      {personSource ? (
        <Trans>Without a token allocation, people's own copies open with no model budget.</Trans>
      ) : (
        <Trans>Add an LLM endpoint you administer: without one, people's own copies open with no model budget.</Trans>
      )}
    </span>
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
  const links = project.remote !== true && dataContext.caps.localFiles && ready !== false;
  // The Code tab says it itself, above the files.
  const unlisted = onAudience || setupTab !== SetupTab.Code ? pending : null;
  const alsoText = <LaunchAlso pending={unlisted} links={links} />;
  const launchNote = (
    <div className="flex w-full flex-col items-start gap-1 empty:hidden">
      {!launching &&
        (unlisted ? (
          fixLink(SetupTab.Code, 'new-deployment-also', alsoText, 'text-muted-foreground')
        ) : links ? (
          <span className="text-xs text-muted-foreground" data-testid="new-deployment-also">
            {alsoText}
          </span>
        ) : null)}
      {missingNote}
    </div>
  );

  if (progress)
    return (
      <Dialog open={open} onOpenChange={(next) => !next && finish()}>
        <DialogContent className="max-w-lg" data-testid="new-deployment-progress">
          <DialogHeader>
            <DialogTitle>
              <Trans>Publish</Trans>
            </DialogTitle>
          </DialogHeader>
          <p className="text-sm font-medium" data-testid="new-deployment-launched">
            {note ? (
              <Trans>{mainAgent?.displayName ?? project.name} is published.</Trans>
            ) : (
              <Trans>Publishing {mainAgent?.displayName ?? project.name}…</Trans>
            )}
          </p>
          <DeployProgress
            key={progress.attempt}
            activity={progress.activity}
            onEnded={(completed, message) => (!completed ? setFailed(true) : message ? setNote(message) : finish())}
          />
          {note && (
            <p className="text-sm" role="status" data-testid="new-deployment-note">
              {note}
            </p>
          )}
          <DialogFooter className="border-t pt-3">
            <Button variant="outline" disabled={launching} onClick={() => finish()} data-testid="new-deployment-hide">
              {failed || note ? <Trans>Done</Trans> : <Trans>Hide</Trans>}
            </Button>
            {failed && (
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
            <Trans>Publish</Trans>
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
          <ChevronRight className="h-3 w-3 rtl:-scale-x-100" />
          <span className={cn(step === DeployStep.Audience && 'font-medium text-foreground')}>
            <Trans>2 Who uses it</Trans>
          </span>
          {step === DeployStep.Setup && (
            <>
              <ChevronRight className="h-3 w-3 rtl:-scale-x-100" />
              <span className="font-medium text-foreground">
                {fromAgent && setupTab === SetupTab.Values ? <Trans>Environment</Trans> : <Trans>Settings</Trans>}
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
                <Trans>Sign in to the hub to publish to a cloud machine.</Trans>
              </p>
            ) : (
              <>
                <div className="flex items-center gap-3">
                  <Label className="w-20 text-xs text-muted-foreground">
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
                  <Label className="w-20 text-xs text-muted-foreground">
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
                {shownBilling === 'hourly' && <AutoPauseField value={idleSeconds} onChange={setIdleSeconds} />}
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
            {/* A project with one agent has nothing to choose: that one is the main agent. */}
            {agents.length > 1 && (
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
                    {!fromAgent && (
                      <SelectItem value={NO_AGENT} className="text-xs">
                        <Trans>No agent</Trans>
                      </SelectItem>
                    )}
                    {agents.map((a) => (
                      <SelectItem key={a.id} value={`${Agent.type}-${a.id}`} className="text-xs">
                        {a.displayName}
                        {`${Agent.type}-${a.id}` === recommended ? ` · ${t`recommended`}` : ''}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
                <span className="basis-full text-xs text-muted-foreground">
                  <Trans>The agent that answers on this machine, and opens for whoever enters it.</Trans>
                </span>
              </div>
            )}
            <div className="grid grid-cols-2 gap-2" role="radiogroup" aria-label={t`Who uses it`}>
              {(
                [
                  [AgentMode.Shared, t`Shared`, t`All users work with the same agent.`],
                  [AgentMode.Private, t`Private`, t`Every user works on their own private copy.`],
                ] as const
              ).map(([value, label, help]) => (
                <button
                  key={value}
                  type="button"
                  role="radio"
                  aria-checked={mode === value}
                  disabled={launching || (value === AgentMode.Private && !mainAgentId)}
                  title={value === AgentMode.Private && !mainAgentId ? t`Pick a main agent first.` : undefined}
                  className={cn(
                    'flex flex-col items-start gap-1 rounded-md border p-3 text-start transition-colors disabled:opacity-50',
                    mode === value ? 'border-primary bg-primary/5' : 'hover:bg-muted/60',
                  )}
                  onClick={() => {
                    setMode(value);
                    setRefused(null);
                  }}
                  data-testid={`new-deployment-audience-${value}`}
                >
                  <span className="text-sm font-medium">{label}</span>
                  <span className="text-xs text-muted-foreground">{help}</span>
                </button>
              ))}
            </div>
            <div className="flex items-center gap-4 text-xs">
              {!fromAgent && (
                <button
                  type="button"
                  className="text-muted-foreground underline-offset-2 hover:text-foreground hover:underline"
                  onClick={() => setStep(DeployStep.Setup)}
                  data-testid="new-deployment-open-settings"
                >
                  <Trans>Settings</Trans>
                </button>
              )}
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
        {/* Settings stay mounted too (hidden): the Secrets line reports what is missing on every step. */}
        {step !== DeployStep.Machine && (
          <div className={cn('flex flex-col gap-3', onAudience && 'hidden')} data-testid="new-deployment-details">
            {!fromAgent && <SetupTabs value={setupTab} onChange={setSetupTab} ready={ready} />}
            <div
              className={cn('flex flex-col gap-3', setupTab !== SetupTab.Agent && 'hidden')}
              data-testid="new-deployment-tab-agent"
            >
              {mainAgentId && <AgentModeFields value={channels} onChange={setChannels} disabled={launching} />}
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
              {current && chosenAllocation === undefined && (
                <p className="text-xs text-muted-foreground" data-testid="new-deployment-allocation-kept">
                  <Trans>The budget it has now stays, unless you set one here.</Trans>
                </p>
              )}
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
            </div>
            <div
              className={cn('flex flex-col gap-3', setupTab !== SetupTab.Values && 'hidden')}
              data-testid="new-deployment-tab-values"
            >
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
                  signIns={signIns}
                  onConnected={reload}
                  typed={typed}
                  refs={refs}
                  savedInProject={savedInProject}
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
        {/* What Publish cannot start without, wherever it is noticed: under "Who uses it" only while there is
            something to fix, under Settings › Code always. Mounted from the start: it reports on every step. */}
        {step !== DeployStep.Machine && (
          <div
            className={cn(onAudience ? ready !== false && 'hidden' : setupTab !== SetupTab.Code && 'hidden')}
            data-testid="new-deployment-checklist"
          >
            <AgentDeployChecklist agent={mainAgent} onReadinessChange={setReady} onPendingChange={setPending} />
          </div>
        )}

        <DialogFooter className="flex-wrap items-center gap-2 border-t pt-3">
          {step === DeployStep.Audience ? (
            <>
              {launchNote}
              <Button
                variant="ghost"
                disabled={launching}
                onClick={() => setStep(DeployStep.Machine)}
                data-testid="new-deployment-back"
              >
                <ChevronLeft className="me-1.5 h-4 w-4 rtl:-scale-x-100" />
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
              <ChevronRight className="ms-1.5 h-4 w-4 rtl:-scale-x-100" />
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
                <ChevronLeft className="me-1.5 h-4 w-4 rtl:-scale-x-100" />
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
            value === tab ? SEGMENTED_ACTIVE : 'text-muted-foreground hover:text-foreground',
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
