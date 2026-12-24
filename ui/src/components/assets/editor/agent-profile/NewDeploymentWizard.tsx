import { Project, TypeId, type Agent } from '@sdk';
import { useEntity } from '@sdk/react/hooks';
import { Trans, useLingui } from '@lingui/react/macro';
import { Laptop, type LucideIcon, Server, X } from 'lucide-react';
import { useMemo, useState } from 'react';

import { Button } from '@src/components/ui/button';

import { NewDeploymentDialog } from './NewDeploymentDialog';
import { OwnMachineDeploy } from './OwnMachineDeploy';
import { useAgentProjectId } from './use-agent-secrets';

/** Where a published agent runs; each place asks the rest in its own dialog, over the agent's page. */
enum Place {
  OwnMachine = 'own-machine',
  Cloud = 'machine',
}

/** Publish, step one: where will it run. Who may use it comes next, and sharing it comes after it is published. */
export function NewDeploymentWizard({
  agent,
  onClose,
  onDeploying,
  onDeployed,
}: {
  agent: Agent;
  onClose: () => void;
  /** Publishing began: from here a refresh belongs where it ends, not on step one. */
  onDeploying: () => void;
  /** It was published: show where. The main agent, when the publish could pick another one. */
  onDeployed: (mainAgent?: Agent | null) => void;
}) {
  const { t } = useLingui();
  const [place, setPlace] = useState<Place | null>(null);
  const projectId = useAgentProjectId(agent);
  const projectTypeId = useMemo(() => (projectId ? new TypeId(Project.type, projectId) : null), [projectId]);
  const { data: project } = useEntity<Project>(projectTypeId);
  const steps = [t`Kind`, t`Settings`, t`Publish`];

  const tile = (Icon: LucideIcon, to: Place, title: string, sub: string) => (
    <button
      type="button"
      disabled={!project}
      onClick={() => setPlace(to)}
      className="flex flex-1 flex-col items-start gap-2 rounded-lg border border-border bg-background p-4 text-start hover:bg-accent disabled:cursor-not-allowed disabled:opacity-50"
      data-testid={`new-deployment-kind-${to}`}
    >
      <Icon className="h-7 w-7 shrink-0 text-primary" />
      <span className="text-sm font-semibold text-foreground">{title}</span>
      <span className="text-xs text-muted-foreground">
        {projectId ? sub : t`Needs the agent's project on this hub.`}
      </span>
    </button>
  );

  return (
    <section data-testid="new-deployment-wizard" className="w-full rounded-xl border bg-card p-5 text-start shadow-sm">
      <div className="mb-2 flex items-center justify-between gap-2">
        <nav className="flex min-w-0 flex-wrap items-center gap-1.5 text-xs" data-testid="new-deployment-crumbs">
          {steps.map((label, i) => (
            <span key={label} className="flex items-center gap-1.5">
              {i > 0 && <span className="text-muted-foreground">›</span>}
              <span className={i === 0 ? 'font-semibold text-foreground' : 'text-muted-foreground'}>
                {i + 1}. {label}
              </span>
            </span>
          ))}
        </nav>
        <div className="flex shrink-0 items-center gap-2">
          <span className="text-xs text-muted-foreground">
            <Trans>Step 1 of {steps.length}</Trans>
          </span>
          <Button
            variant="ghost"
            size="icon"
            className="h-6 w-6"
            aria-label={t`Close`}
            title={t`Close`}
            onClick={onClose}
            data-testid="new-deployment-close"
          >
            <X className="h-4 w-4" />
          </Button>
        </div>
      </div>
      <h2 className="mb-3 text-base font-semibold">
        <Trans>Publish — where will it run?</Trans>
      </h2>
      <div className="flex flex-col gap-3 sm:flex-row">
        {tile(
          Laptop,
          Place.OwnMachine,
          t`Your own machine`,
          t`Any VM — Azure, GCP, AWS, on-prem. Can sit behind a firewall.`,
        )}
        {tile(Server, Place.Cloud, t`Flowpad cloud`, t`We run the machine.`)}
      </div>
      {project && (
        <OwnMachineDeploy
          agent={agent}
          project={project}
          open={place === Place.OwnMachine}
          onClose={() => setPlace(null)}
          onDeploying={onDeploying}
          onDeployed={() => onDeployed()}
        />
      )}
      {project && place === Place.Cloud && (
        <NewDeploymentDialog
          project={project}
          presetMainAgentId={agent.id}
          fromAgent
          open
          onOpenChange={(open) => !open && setPlace(null)}
          onLaunching={onDeploying}
          onLaunched={(_id, mainAgent) => onDeployed(mainAgent)}
        />
      )}
    </section>
  );
}
