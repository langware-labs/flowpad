/**
 * How one deployment is run: the version on its machine, what pays for it, its credentials, and under Advanced
 * what differs from the agent and what the machine itself serves.
 */
import { DEFAULT_CREDENTIAL_ENVIRONMENT, type Agent, type Deployment, type Project } from '@sdk';
import { Trans, useLingui } from '@lingui/react/macro';
import { Loader2 } from 'lucide-react';
import { useState } from 'react';
import { useQueryClient } from '@tanstack/react-query';

import { AgentPlaceConfig } from '@src/components/assets/editor/agent-profile/AgentPlaceConfig';
import { AgentPlaceSecrets } from '@src/components/assets/editor/agent-profile/AgentPlaceSecrets';
import { DeploymentFundingCard } from '@src/components/assets/editor/agent-profile/deployment/DeploymentFunding';
import { DeploymentHealth } from '@src/components/assets/editor/agent-profile/deployment/DeploymentHealth';
import { AdvancedSettings, SettingsGroup, SettingsLine } from '@src/components/settings/settings-card';
import { Button } from '@src/components/ui/button';
import { Checkbox } from '@src/components/ui/checkbox';
import { Input } from '@src/components/ui/input';

import { useSourceLabel } from './DeploymentContext';
import { DeploymentVersionNote } from './DeploymentVersionNote';
import { hubDeploymentKey, takesUpdates, useDeploymentUpdate, useUpdateSource } from './use-deployment-update';

interface DeploymentSettingsProps {
  project: Project;
  deployment: Deployment;
  /** Its main agent, when it has one (what differs here differs from the agent). */
  mainAgent: Agent | null;
}

export function DeploymentSettings({ project, deployment, mainAgent }: DeploymentSettingsProps) {
  const { t } = useLingui();
  const sourceLabel = useSourceLabel()(deployment);
  const { update: requestUpdate, updating } = useDeploymentUpdate(deployment);
  const [ref, setRef] = useState('');
  const { local: localVersion, newer: publish, source: newest } = useUpdateSource(deployment);
  /** Run it without waiting for the agent to be quiet. */
  const [now, setNow] = useState(false);
  const [nothingNew, setNothingNew] = useState(false);
  const local = deployment.isLocal;
  const updatable = takesUpdates(deployment);
  const queryClient = useQueryClient();
  /** A row held on the hub only is not pushed here. */
  const refresh = () => queryClient.invalidateQueries({ queryKey: hubDeploymentKey(deployment.id) });
  const locked = updating || !!deployment.pending_upgrade?.started_at;
  const services = deployment.exposes ?? [];

  /** Bring the machine to *commit*, or to the newest version when none is named. */
  const update = async (commit?: string) => {
    const answer = await requestUpdate(
      commit ? { kind: deployment.source_kind, ref: commit, ...(now ? { now } : {}) } : newest(now),
    );
    setNothingNew(!!answer && !answer.pending_upgrade);
    if (!answer) return;
    setRef('');
    setNow(false);
  };

  return (
    <div className="flex w-full max-w-[760px] flex-col gap-5" data-testid="deployment-settings">
      {!local && (
        <SettingsGroup title={<Trans>Version</Trans>}>
          <SettingsLine
            label={
              <span title={sourceLabel} data-testid="deployment-source">
                {deployment.source_version ? t`Version ${deployment.source_version}` : sourceLabel}
              </span>
            }
            sub={
              updatable ? (
                <DeploymentVersionNote
                  local={localVersion}
                  newer={publish}
                  nothingNew={nothingNew && !deployment.pending_upgrade}
                />
              ) : (
                <Trans>A new user's machine starts on the version published last. Publish again to change it.</Trans>
              )
            }
          >
            {updatable && (
              <span className="flex flex-col items-end gap-1.5">
                <Button
                  size="sm"
                  variant={publish ? 'default' : 'outline'}
                  disabled={locked}
                  onClick={() => void update()}
                  data-testid="project-deployment-update"
                >
                  {updating && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                  {publish ? <Trans>Publish and update</Trans> : <Trans>Update</Trans>}
                </Button>
                <label
                  className="flex items-center gap-1.5 text-xs text-muted-foreground"
                  title={t`Waits only for an answer being given, not until the agent has been quiet for 10 minutes`}
                >
                  <Checkbox
                    className="h-3.5 w-3.5 rounded-[3px]"
                    checked={now}
                    disabled={locked}
                    onCheckedChange={(checked) => setNow(checked === true)}
                    data-testid="project-deployment-update-now"
                  />
                  <Trans>Update now</Trans>
                </label>
              </span>
            )}
          </SettingsLine>
        </SettingsGroup>
      )}
      <DeploymentFundingCard project={project} agent={mainAgent} deployment={deployment} />
      {!local && <AgentPlaceSecrets project={project} deployment={deployment} mainAgent={mainAgent} />}
      <AdvancedSettings hint={t`overrides, environment, services`}>
        {mainAgent && <AgentPlaceConfig agent={mainAgent} deployment={deployment} onChanged={refresh} />}
        <SettingsGroup title={<Trans>Machine</Trans>}>
          <SettingsLine label={<Trans>Environment</Trans>}>
            <span
              className="font-mono text-xs text-muted-foreground"
              title={t`Credential environment this deployment reads`}
              data-testid="project-deployment-environment"
            >
              {deployment.environment || DEFAULT_CREDENTIAL_ENVIRONMENT}
            </span>
          </SettingsLine>
          {services.length > 0 && (
            <SettingsLine label={<Trans>Answers on</Trans>}>
              <span
                className="font-mono text-xs text-muted-foreground"
                title={services.map((s) => `${s.name}: ${s.subkind}, ${s.protocol.spec_kind}`).join('\n')}
                data-testid="deployment-resources"
              >
                {services.map((s) => s.name).join(' · ')}
              </span>
            </SettingsLine>
          )}
          {local ? (
            <SettingsLine label={<Trans>Source</Trans>}>
              <span className="font-mono text-xs text-muted-foreground" data-testid="deployment-source">
                {sourceLabel}
              </span>
            </SettingsLine>
          ) : (
            updatable && (
              <SettingsLine label={<Trans>Run a specific commit</Trans>}>
                <Input
                  className="h-8 w-36 font-mono text-xs"
                  value={ref}
                  placeholder={
                    (deployment.source_kind === 'commit'
                      ? (deployment.source_revision ?? deployment.source_ref)?.slice(0, 8)
                      : deployment.source_ref) ?? deployment.source_kind
                  }
                  aria-label={t`Run a specific commit`}
                  disabled={locked}
                  onChange={(e) => setRef(e.target.value)}
                  data-testid="project-deployment-update-ref"
                />
                <Button
                  size="sm"
                  variant="outline"
                  disabled={locked || !ref.trim()}
                  onClick={() => void update(ref.trim())}
                  data-testid="project-deployment-update-to-ref"
                >
                  <Trans>Update</Trans>
                </Button>
              </SettingsLine>
            )
          )}
          <DeploymentHealth deployment={deployment} />
        </SettingsGroup>
      </AdvancedSettings>
    </div>
  );
}
