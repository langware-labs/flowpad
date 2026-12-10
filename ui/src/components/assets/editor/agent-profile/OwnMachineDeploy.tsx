import type { Agent, AgentRequirement, Project } from '@sdk';
import { isTerminal } from '@sdk/activity';
import { Trans, useLingui } from '@lingui/react/macro';
import { Loader2 } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';

import { AddMachineDialog } from '@src/components/hub/AddMachineDialog';
import { Button } from '@src/components/ui/button';
import { CopyButton } from '@src/components/ui/copy-button';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@src/components/ui/dialog';
import { errorMessage } from '@src/lib/error-message';
import { notify } from '@src/notifications';
import { useActivitySpec } from '@src/store/activity-store';

import { DeploymentSecretsGate } from './DeploymentSecretsGate';
import { DeploymentEnvironmentTable, envRows, referencedValues, type EnvRef } from './DeploymentEnvironmentTable';
import { notReadyOf, typedValues, type NotReadyRefusal } from './DeploymentValueFields';
import { findDeploymentMove, MoveDeploymentDialog, type DeploymentMove } from './MoveDeployment';

/** What the person runs on the machine: installs Flowpad and asks the hub to enroll it. */
const RUN_THERE = 'uv tool install flowpad && flow connect';

/** An approved machine and the placement its deploy planned. */
interface OwnMachine {
  nodeId: string;
  deploymentId?: string;
  /** The person confirmed moving `deploymentId` here from the machine it runs on. */
  move?: boolean;
}

/** By agent, until its deploy lands: a machine already approved shows no second code, so a retry reuses it. */
const unfinished = new Map<string, OwnMachine>();

/**
 * "Your own machine": the person runs one command on any machine, types the code it shows, approves it, and
 * the agent is deployed on that machine at once. A refused or failed deploy stays here with what it lacks and a
 * retry on the same machine. An agent already running elsewhere is moved here only once confirmed. The hub only accepts it for a machine the person owns and an agent that is not open
 * to others (`project_deploy.own_machine_for`).
 */
export function OwnMachineDeploy({
  agent,
  project,
  open,
  onClose,
  onDeployed,
}: {
  agent: Agent;
  project: Project;
  open: boolean;
  onClose: () => void;
  onDeployed: (deploymentId: string | undefined) => void;
}) {
  const { t } = useLingui();
  const [approving, setApproving] = useState(false);
  const [machine, setMachine] = useState<OwnMachine | null>(() => unfinished.get(agent.id) ?? null);
  const [sending, setSending] = useState(false);
  // Taken on: the machine is placed after the answer, told on the project's `deploy` activity. `before` is the
  // activity that was there when it was asked, so an earlier deploy's end is never read as this one's.
  const [placing, setPlacing] = useState<{ before?: string } | null>(null);
  const [failure, setFailure] = useState<string | null>(null);
  const [refused, setRefused] = useState<NotReadyRefusal | null>(null);
  const [asking, setAsking] = useState<(DeploymentMove & { nodeId: string }) | null>(null);
  const [needs, setNeeds] = useState<AgentRequirement[]>([]);
  const [typed, setTyped] = useState<Record<string, string>>({});
  const [refs, setRefs] = useState<Record<string, EnvRef>>({});
  const rows = useMemo(() => envRows(needs), [needs]);
  const activity = useActivitySpec('deploy', project.typeId.toString());
  const busy = sending || !!placing;

  useEffect(() => {
    if (!open) return;
    let live = true;
    // Not needed to deploy: without it the refusal still names what is missing.
    void project
      .requirements(agent.typeId.toString())
      .then((wanted) => live && setNeeds(wanted.filter((r) => r.kind !== 'funding')))
      .catch(() => {});
    return () => {
      live = false;
    };
  }, [open, project, agent]);

  const keep = (next: OwnMachine | null) => {
    if (next) unfinished.set(agent.id, next);
    else unfinished.delete(agent.id);
    setMachine(next);
  };

  const done = (deploymentId: string | undefined) => {
    keep(null);
    notify.info({ title: t`Deployment running on your machine` });
    onClose();
    onDeployed(deploymentId);
  };

  useEffect(() => {
    if (!placing || !activity || activity.activity_id === placing.before || !isTerminal(activity)) return;
    setPlacing(null);
    if (activity.state === 'completed') done(machine?.deploymentId);
    else setFailure(activity.message ?? t`Deploy failed.`);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [placing, activity]);

  const deployOn = async (target: OwnMachine) => {
    keep(target);
    setSending(true);
    setFailure(null);
    const before = activity?.activity_id;
    try {
      const move = target.move ? null : await findDeploymentMove(project, agent.id, { nodeId: target.nodeId });
      if (move) return setAsking({ ...move, nodeId: target.nodeId });
      const data = await project.deploy({
        nodeId: target.nodeId,
        deploymentId: target.deploymentId,
        confirmMove: target.move,
        mainAgentId: agent.typeId.toString(),
        identity: 'deployment',
        values: typedValues(needs, typed),
        references: referencedValues(rows, refs),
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
      const message = errorMessage(e, t`The hub refused the deployment.`);
      setFailure(message);
      notify.error({ title: t`Could not deploy on your machine`, message, error: e, forceToast: true });
    } finally {
      setSending(false);
    }
  };

  const forget = () => {
    keep(null);
    setFailure(null);
    setRefused(null);
  };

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
              typed={typed}
              refs={refs}
              projectId={project.id}
              disabled={busy}
              madeAtLaunch={() => false}
              onOwnKey={() => undefined}
              onTyped={(name, value) => setTyped((prev) => ({ ...prev, [name]: value }))}
              onRef={(name, ref) =>
                setRefs((prev) => {
                  const rest = Object.fromEntries(Object.entries(prev).filter(([k]) => k !== name));
                  return ref ? { ...rest, [name]: ref } : rest;
                })
              }
            />
          )}
          {failure && (
            <p className="text-sm text-destructive" role="alert" data-testid="own-machine-failure">
              {failure}
            </p>
          )}
          {busy ? (
            <Button disabled data-testid="own-machine-deploying">
              <Loader2 className="me-2 h-4 w-4 animate-spin" />
              <Trans>Deploying…</Trans>
            </Button>
          ) : machine ? (
            <>
              <Button
                onClick={() => void deployOn(machine)}
                disabled={refused?.readiness.ready === false}
                data-testid="own-machine-retry"
              >
                <Trans>Try again</Trans>
              </Button>
              <Button variant="ghost" onClick={forget} data-testid="own-machine-another">
                <Trans>Use another machine</Trans>
              </Button>
            </>
          ) : (
            <Button onClick={() => setApproving(true)} data-testid="own-machine-enter-code">
              <Trans>I have the code</Trans>
            </Button>
          )}
        </DialogContent>
      </Dialog>
      <MoveDeploymentDialog
        agentName={agent.name ?? ''}
        move={asking}
        onClose={() => setAsking(null)}
        onConfirm={() =>
          asking && void deployOn({ nodeId: asking.nodeId, deploymentId: asking.deploymentId, move: true })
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
