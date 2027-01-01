import { ComputeNode, Deployment, MachineInstallState, TypeId } from '@sdk';
import type { Agent, AgentTokenAllocation, MoveSharing, Project } from '@sdk';
import { isTerminal } from '@sdk/activity';
import { useAuth } from '@sdk/react/hooks';
import { Trans, useLingui } from '@lingui/react/macro';
import { Loader2, Trash2 } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';

import { AddMachineDialog } from '@src/components/hub/AddMachineDialog';
import { Button } from '@src/components/ui/button';
import { CopyButton } from '@src/components/ui/copy-button';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@src/components/ui/dialog';
import { useEntity } from '@src/hooks/entity-hooks';
import { isUserMachine, useSandboxes } from '@src/hooks/use-sandboxes';
import { withVersionChoice } from '@src/components/version-choice/version-choice';
import { errorMessage } from '@src/lib/error-message';
import { useActivitySpec } from '@src/store/activity-store';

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
import {
  findDeploymentMove,
  isOpenByLink,
  isSharingOpen,
  MoveDeploymentDialog,
  type DeploymentMove,
} from './MoveDeployment';
import { TokenAllocationField, tokenAllocationComplete, useTokenAllocationProblem } from './TokenAllocationField';
import { useAgentSecrets } from './use-agent-secrets';
import { useEnvironmentNeeds } from './use-environment-needs';
import { namedPeople } from './use-share-people';

/** What the person runs on the machine: installs Flowpad and asks the hub to enroll it. */
const RUN_THERE = 'uv tool install flowpad && flow connect';

/** An approved machine and the placement its deploy planned. */
interface OwnMachine {
  nodeId: string;
  deploymentId?: string;
  /** The person confirmed moving `deploymentId` here from the machine it runs on. */
  move?: boolean;
  /** What they chose for its open public link and invite codes. */
  sharing?: MoveSharing;
  /** The hub refused the move because they are open: the question asks what becomes of them. */
  sharingOpen?: boolean;
}

/** By agent, until its deploy lands: a machine already approved shows no second code, so a retry reuses it. */
const unfinished = new Map<string, OwnMachine>();

/**
 * "Your own machine": the person runs one command on any machine, types the code it shows, approves it, and
 * the agent is deployed on that machine at once. A refused or failed deploy stays here with what it lacks and a
 * retry on the same machine. An agent already running elsewhere is moved here only once confirmed, and its open public
 * link and invite codes come along only when the person says so. The hub only accepts it for a machine the person owns
 * (`project_deploy.own_machine_for`).
 */
export function OwnMachineDeploy({
  agent,
  project,
  open,
  onClose,
  onDeploying,
  onDeployed,
}: {
  agent: Agent;
  project: Project;
  open: boolean;
  onClose: () => void;
  /** The deploy is on its way: what follows ends in `onDeployed`, or in an error said here. */
  onDeploying?: () => void;
  onDeployed: (deploymentId: string | undefined) => void;
}) {
  const { t } = useLingui();
  const { currentUser } = useAuth();
  const [approving, setApproving] = useState(false);
  const [machine, setMachine] = useState<OwnMachine | null>(() => unfinished.get(agent.id) ?? null);
  const [sending, setSending] = useState(false);
  // Taken on: the machine is placed after the answer, told on the project's `deploy` activity. `before` is the
  // activity that was there when it was asked, so an earlier deploy's end is never read as this one's.
  const [placing, setPlacing] = useState<{ before?: string } | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  // What a finished deploy left to say: read here before the dialog closes.
  const [note, setNote] = useState<string | null>(null);
  const [refused, setRefused] = useState<NotReadyRefusal | null>(null);
  const [asking, setAsking] = useState<(DeploymentMove & { nodeId: string }) | null>(null);
  const [typed, setTyped] = useState<Record<string, string>>({});
  const [refs, setRefs] = useState<Record<string, EnvRef>>({});
  // A hub-made key the person chose to supply themselves instead.
  const [ownKeys, setOwnKeys] = useState<string[]>([]);
  // `undefined`: not touched — a deployment that exists keeps its budget; `null`, unchecked, gives it up for the
  // owner's capped default.
  const [chosenAllocation, setTokenAllocation] = useState<AgentTokenAllocation | null | undefined>(undefined);
  const tokenAllocation = chosenAllocation ?? null;
  const allocationProblem = useTokenAllocationProblem(tokenAllocation);
  const allocationBlocked = !tokenAllocationComplete(tokenAllocation) || !!allocationProblem;
  const { setNames: savedInProject } = useAgentSecrets(agent);
  const { needs, signIns, reload } = useEnvironmentNeeds(project, agent.typeId.toString(), open, savedInProject);
  const rows = useMemo(() => envRows(needs), [needs]);
  const hubMakesKey = useHubMakesCloudKey();
  const madeAtLaunch = (row: EnvRow) =>
    row.hubMade && hubMakesKey && !ownKeys.includes(row.variable) && !typed[row.variable] && !refs[row.variable];
  const activity = useActivitySpec('deploy', project.typeId.toString());
  // What the machine lacks that Flowpad can install there, asked once a deploy on it failed; installing: since when.
  const [missing, setMissing] = useState<string[] | null>(null);
  const [installing, setInstalling] = useState<{ before?: string | null } | null>(null);
  // A failed install is said on its own: the missing list it was started from still shows beside it.
  const [installFailure, setInstallFailure] = useState<string | null>(null);
  const placementId = machine?.deploymentId;
  const placementTypeId = useMemo(() => (placementId ? new TypeId(Deployment.type, placementId) : null), [placementId]);
  // Watched: the machine pushes `installed` / `install_failed` as this placement's status, and nothing polls.
  const { data: placed } = useEntity<Deployment>(placementTypeId, { watch: true });
  const busy = sending || !!placing || !!installing;
  // The command the machine's refusal names for installing what it lacks (`flow wizard run …`), to run there by hand.
  const runThere = failure?.match(/`(flow [^`]+)`/)?.[1];

  const keep = (next: OwnMachine | null) => {
    if (next) unfinished.set(agent.id, next);
    else unfinished.delete(agent.id);
    setMachine(next);
  };

  const done = (deploymentId: string | undefined) => {
    keep(null);
    setNote(null);
    onClose();
    onDeployed(deploymentId);
  };

  useEffect(() => {
    if (!placing || !activity || activity.activity_id === placing.before || !isTerminal(activity)) return;
    setPlacing(null);
    if (activity.state === 'completed' && activity.message && open) setNote(activity.message);
    else if (activity.state === 'completed') done(machine?.deploymentId);
    else setFailure(activity.message ?? t`Publishing failed.`);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [placing, activity]);

  useEffect(() => {
    if (!failure || !machine || !placed || installing) return;
    let live = true;
    void placed
      .installOnMachine(machine.nodeId, false)
      .then((answer) => live && setMissing(answer.missing))
      .catch(() => live && setMissing([]));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [failure, machine?.nodeId, placed?.id]);

  // The machine says when the install ends, as this placement's status: deploy again on it, nothing polls.
  const state = placed?.status?.provider_state;
  useEffect(() => {
    if (!installing || !machine || placed?.status?.observed_at === installing.before) return;
    if (state === MachineInstallState.Installed) {
      setInstalling(null);
      setMissing(null);
      void deployOn(machine);
    } else if (state === MachineInstallState.Failed) {
      setInstalling(null);
      setInstallFailure(placed?.status?.message ?? t`The install on your machine failed.`);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [installing, state, placed?.status?.observed_at]);

  const installThere = async () => {
    if (!machine || !placed) return;
    setInstalling({ before: placed.status?.observed_at });
    setInstallFailure(null);
    try {
      const answer = await placed.installOnMachine(machine.nodeId, true);
      if (!answer.installing) {
        setInstalling(null);
        void deployOn(machine);
      }
    } catch (e) {
      setInstalling(null);
      setInstallFailure(errorMessage(e, t`Could not start the install on your machine.`));
    }
  };

  const deploy: Project['deploy'] = (args) => withVersionChoice(() => project.deploy(args));

  const deployOn = async (target: OwnMachine) => {
    keep(target);
    setSending(true);
    setFailure(null);
    setInstallFailure(null);
    setMissing(null);
    const before = activity?.activity_id;
    try {
      const move = target.move ? null : await findDeploymentMove(project, agent.id, { nodeId: target.nodeId });
      if (move) {
        const [openByLink, named] = await Promise.all([
          target.sharingOpen || isOpenByLink(agent, move.deploymentId),
          namedPeople(move.deploymentId, currentUser?.id),
        ]);
        return setAsking({ ...move, openByLink, named, nodeId: target.nodeId });
      }
      onDeploying?.();
      const data = await deploy({
        nodeId: target.nodeId,
        deploymentId: target.deploymentId,
        confirmMove: target.move,
        moveSharing: target.sharing,
        mainAgentId: agent.typeId.toString(),
        identity: 'deployment',
        tokenAllocation: chosenAllocation,
        values: typedValues(needs, typed),
        references: referencedValues(rows, refs),
        monitorKey: rows.some(madeAtLaunch) || undefined,
        acceptMissing: refused ? true : undefined,
      });
      const deploymentId = data.deployment?.id ?? data.deployment_id;
      setRefused(null);
      if (!data.activity) return done(deploymentId);
      keep({ ...target, deploymentId });
      setPlacing({ before });
    } catch (e) {
      const notReady = notReadyOf(e);
      setRefused(notReady);
      if (notReady) return keep({ ...target, deploymentId: notReady.deployment.id });
      if (isSharingOpen(e)) keep({ ...target, move: false, sharingOpen: true });
      setFailure(errorMessage(e, t`The hub refused the deployment.`));
    } finally {
      setSending(false);
    }
  };

  const forget = () => {
    keep(null);
    setFailure(null);
    setInstallFailure(null);
    setMissing(null);
    setRefused(null);
  };

  // A refusal that names the command installing what is missing: run it on the machine by hand.
  const runThereBox = runThere && (
    <div className="flex flex-col gap-1 rounded-md border bg-muted/40 p-3">
      <span className="text-xs text-muted-foreground">
        <Trans>Or run this on the machine:</Trans>
      </span>
      <div className="flex items-center gap-2">
        <code className="flex-1 break-all text-xs" data-testid="own-machine-run-there">
          {runThere}
        </code>
        <CopyButton value={runThere} title={t`Copy the command`} />
      </div>
    </div>
  );

  if (note)
    return (
      <Dialog open onOpenChange={(next) => !next && done(machine?.deploymentId)}>
        <DialogContent className="sm:max-w-md" data-testid="own-machine-published">
          <DialogHeader>
            <DialogTitle>
              <Trans>{agent.displayName} is published.</Trans>
            </DialogTitle>
            <DialogDescription data-testid="own-machine-note">{note}</DialogDescription>
          </DialogHeader>
          <Button onClick={() => done(machine?.deploymentId)} data-testid="own-machine-done">
            <Trans>Done</Trans>
          </Button>
        </DialogContent>
      </Dialog>
    );

  return (
    <>
      <Dialog open={open} onOpenChange={(next) => !next && !sending && onClose()}>
        <DialogContent className="max-h-[85vh] overflow-y-auto sm:max-w-md" data-testid="own-machine-deploy">
          <DialogHeader>
            <DialogTitle>
              <Trans>Run this on your machine</Trans>
            </DialogTitle>
            <DialogDescription>
              <Trans>
                Any machine you own: a VM, a server behind a firewall. It installs Flowpad and shows a code — enter the
                code here and approve it.
              </Trans>
            </DialogDescription>
          </DialogHeader>
          {!machine && (
            <div className="flex items-center gap-2 rounded-md border bg-muted/40 p-3">
              <code className="flex-1 break-all text-xs" data-testid="own-machine-command">
                {RUN_THERE}
              </code>
              <CopyButton value={RUN_THERE} title={t`Copy the command`} />
            </div>
          )}
          {refused ? (
            <DeploymentSecretsGate
              project={project}
              deployment={refused.deployment}
              readiness={refused.readiness}
              onChange={(readiness) => setRefused({ ...refused, readiness })}
            />
          ) : (
            <DeploymentEnvironmentTable
              rows={rows}
              signIns={signIns}
              onConnected={reload}
              typed={typed}
              refs={refs}
              savedInProject={savedInProject}
              projectId={project.id}
              disabled={busy}
              madeAtLaunch={madeAtLaunch}
              canMakeKey={hubMakesKey}
              onOwnKey={(variable) => setOwnKeys((prev) => [...prev, variable])}
              onHubKey={(variable) => setOwnKeys((prev) => prev.filter((v) => v !== variable))}
              onTyped={(name, value) => setTyped((prev) => ({ ...prev, [name]: value }))}
              onRef={(name, ref) =>
                setRefs((prev) => {
                  const rest = Object.fromEntries(Object.entries(prev).filter(([k]) => k !== name));
                  return ref ? { ...rest, [name]: ref } : rest;
                })
              }
            />
          )}
          <TokenAllocationField
            project={project}
            mainAgent={agent}
            nodeId={machine?.nodeId ?? null}
            deploymentId={machine?.deploymentId ?? null}
            identity="deployment"
            value={tokenAllocation}
            onChange={setTokenAllocation}
            disabled={busy}
          />
          {/* What is missing says it in one line, with the way to install it: the hub's long refusal adds nothing.
              While the machine is asked what it lacks, the refusal waits for that answer instead of flashing. */}
          {failure && !runThere && !missing?.length && (missing !== null || !machine || !placed) && (
            <p className="text-sm text-destructive" role="alert" data-testid="own-machine-failure">
              {failure}
            </p>
          )}
          {installFailure && (
            <p className="text-sm text-destructive" role="alert" data-testid="own-machine-install-failure">
              {installFailure}
            </p>
          )}
          {installing ? (
            <Button disabled data-testid="own-machine-installing">
              <Loader2 className="me-2 h-4 w-4 animate-spin" />
              <Trans>Installing on your machine…</Trans>
            </Button>
          ) : busy ? (
            <Button disabled data-testid="own-machine-deploying">
              <Loader2 className="me-2 h-4 w-4 animate-spin" />
              <Trans>Publishing…</Trans>
            </Button>
          ) : machine && missing?.length ? (
            <>
              <p className="text-sm text-muted-foreground" data-testid="own-machine-missing">
                <Trans>Missing on that machine: {missing.join(', ')}</Trans>
              </p>
              <Button onClick={() => void installThere()} data-testid="own-machine-install">
                <Trans>Install it there</Trans>
              </Button>
              {runThereBox}
              <Button variant="ghost" onClick={forget} data-testid="own-machine-another">
                <Trans>Use another machine</Trans>
              </Button>
            </>
          ) : machine ? (
            <>
              <Button
                onClick={() => void deployOn(machine)}
                disabled={allocationBlocked}
                data-testid="own-machine-retry"
              >
                {refused?.readiness.ready === false ? <Trans>Publish anyway</Trans> : <Trans>Try again</Trans>}
              </Button>
              {runThereBox}
              <Button variant="ghost" onClick={forget} data-testid="own-machine-another">
                <Trans>Use another machine</Trans>
              </Button>
            </>
          ) : (
            <>
              <YourMachines onPick={(nodeId) => void deployOn({ nodeId })} disabled={allocationBlocked} />
              <Button
                onClick={() => setApproving(true)}
                disabled={allocationBlocked}
                data-testid="own-machine-enter-code"
              >
                <Trans>I have the code</Trans>
              </Button>
            </>
          )}
        </DialogContent>
      </Dialog>
      <MoveDeploymentDialog
        agentName={agent.name ?? ''}
        move={asking}
        onClose={() => setAsking(null)}
        onConfirm={(move, sharing) =>
          asking && void deployOn({ nodeId: asking.nodeId, deploymentId: move.deploymentId, move: true, sharing })
        }
      />
      <AddMachineDialog
        open={approving}
        onOpenChange={setApproving}
        onApproved={(nodeId) => void deployOn({ nodeId })}
      />
    </>
  );
}

/**
 * The person's enrolled machines, folded under one link: `flow connect` on a signed-in machine shows no code, so it
 * is picked here. Whether one is online is not shown (the desktop cannot read a hub machine's status); a machine
 * that is gone is removed here, from the hub, so it is not offered again.
 */
function YourMachines({ onPick, disabled }: { onPick: (nodeId: string) => void; disabled?: boolean }) {
  const { t } = useLingui();
  const { sandboxes, deleteSandbox, deletingIds } = useSandboxes();
  const [shown, setShown] = useState(false);
  // Said here, in the dialog: a notification is only for a message arriving.
  const [removeFailure, setRemoveFailure] = useState<string | null>(null);
  const machines = sandboxes.filter(isUserMachine);
  if (!machines.length) return null;
  const remove = async (node: ComputeNode) => {
    setRemoveFailure(null);
    try {
      await deleteSandbox(node);
    } catch (e) {
      setRemoveFailure(errorMessage(e, t`Could not remove the machine.`));
    }
  };
  return (
    <div className="space-y-2" data-testid="own-machine-yours">
      <button
        type="button"
        className="text-sm text-muted-foreground underline underline-offset-4 hover:text-foreground"
        aria-expanded={shown}
        onClick={() => setShown((v) => !v)}
        data-testid="own-machine-yours-toggle"
      >
        <Trans>Your machines</Trans>
      </button>
      {shown &&
        machines.map((node) => (
          <div key={node.id} className="flex items-center justify-between gap-2 rounded-md border p-2">
            <span className="truncate text-sm">{node.name}</span>
            <div className="flex items-center gap-1">
              <Button size="sm" onClick={() => onPick(node.id)} disabled={disabled} data-testid="own-machine-pick">
                <Trans>Publish here</Trans>
              </Button>
              <Button
                size="sm"
                variant="ghost"
                onClick={() => void remove(node)}
                disabled={deletingIds.has(node.id)}
                aria-label={t`Remove this machine`}
                data-testid="own-machine-remove"
              >
                {deletingIds.has(node.id) ? (
                  <Loader2 className="h-4 w-4 animate-spin" />
                ) : (
                  <Trash2 className="h-4 w-4" />
                )}
              </Button>
            </div>
          </div>
        ))}
      {removeFailure && (
        <p className="text-sm text-destructive" role="alert" data-testid="own-machine-remove-failure">
          {removeFailure}
        </p>
      )}
    </div>
  );
}
