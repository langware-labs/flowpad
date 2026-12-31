import { Trans, useLingui } from '@lingui/react/macro';
import { AgentMode, Deployment, type TypeId } from '@sdk';
import React, { useEffect, useRef, useState } from 'react';
import { useParams } from 'react-router';

import { RuntimeStrip } from '@src/components/top-nav-bar/RuntimeStrip';
import { Button } from '@src/components/ui/button';
import { errorMessage, errorStatus } from '@src/lib/error-message';

import { entityLandingModel, parseEntityLandingParams } from './entity-landing-model';
import { EntityLandingGate, EntityLandingView, EntityNotFound } from './entry-shell';
import { OpeningSandbox } from './OpeningSandbox';

/**
 * `/deployment/<id>` — where an accepted invitation to a deployment lands (the hub's `build_entity_url`).
 *
 * The page goes straight into the machine, as an invite link does (`OpenPcLanding`): the person's own of a private
 * deployment, the one everybody enters of a shared one. Whoever the hub refuses, and a shared deployment with no agent,
 * get the generic landing.
 */
const DeploymentLanding: React.FC = () => {
  const { deploymentId } = useParams<{ deploymentId: string }>();
  const typeId = parseEntityLandingParams(Deployment.type, deploymentId);
  if (!typeId) return <EntityNotFound type={Deployment.type} id={deploymentId ?? ''} />;

  return (
    <EntityLandingGate key={typeId.toString()} typeId={typeId}>
      {(entity) => <OpenDeployment typeId={typeId} deployment={entity as Deployment} />}
    </EntityLandingGate>
  );
};

const OpenDeployment: React.FC<{ typeId: TypeId; deployment: Deployment }> = ({ typeId, deployment }) => {
  const { t } = useLingui();
  const shared = deployment.agent_mode === AgentMode.Shared;
  const opens = deployment.agent_mode === AgentMode.Private || (shared && !!deployment.main_agent_id);
  const [phase, setPhase] = useState<'opening' | 'failed' | 'not-mine'>(opens ? 'opening' : 'not-mine');
  const [problem, setProblem] = useState('');
  const model = entityLandingModel(typeId, { displayName: deployment.displayName });

  // One call per attempt: a second one would wait for the same machine.
  const asked = useRef(false);
  useEffect(() => {
    if (phase !== 'opening' || asked.current) return;
    asked.current = true;
    deployment
      .openMachine()
      .then((url) => window.location.assign(url))
      .catch((e: unknown) => {
        asked.current = false;
        setProblem(errorMessage(e, t`Couldn't open a sandbox.`));
        setPhase(errorStatus(e) === 403 ? 'not-mine' : 'failed');
      });
  }, [phase, deployment, t]);

  if (phase === 'not-mine') return <EntityLandingView typeId={typeId} model={model} />;
  return (
    <div className="flex min-h-screen flex-col bg-background">
      <RuntimeStrip />
      <div className="flex flex-1 items-center justify-center p-6">
        <div className="w-full max-w-md rounded-lg border border-border p-5">
          {phase === 'opening' ? (
            <OpeningSandbox name={model.displayName} testId="deployment-opening" shared={shared} />
          ) : (
            <div className="flex flex-col items-center gap-3 text-center">
              <p className="text-sm" role="alert" data-testid="deployment-open-error">
                {problem}
              </p>
              <Button size="sm" onClick={() => setPhase('opening')} data-testid="deployment-open-retry">
                <Trans>Try again</Trans>
              </Button>
            </div>
          )}
        </div>
      </div>
    </div>
  );
};

export default DeploymentLanding;
