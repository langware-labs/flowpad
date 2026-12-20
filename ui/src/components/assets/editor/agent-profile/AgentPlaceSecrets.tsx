import { useCallback, useEffect, useState } from 'react';
import { Loader2 } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import {
  credentialsService,
  type Agent,
  type AgentReadiness,
  type Deployment,
  type DeploymentSecretsInventory,
  type Project,
} from '@sdk';
import { isHubOnly } from '@sdk/utils/hub-runtime';

import { errorMessage } from '@src/lib/error-message';
import { notify } from '@src/notifications';
import { formatTimeAgoShort } from '@src/utils/format-time-ago';

import { channelLabel } from '@src/components/conversation/channel-attribution';
import { SettingsGroup, SettingsLine } from '@src/components/settings/settings-card';
import { Button } from '@src/components/ui/button';
import { Input } from '@src/components/ui/input';

import { DeploymentSecretsGate } from './DeploymentSecretsGate';
import { overrideRows, requiredCredentials, type DeclaredCredential, type OverrideRow } from './project-secrets';

interface AgentPlaceSecretsProps {
  project: Project;
  deployment: Deployment;
  /** Its main agent: on the hub page, which has no readiness, the required credentials are read from it. */
  mainAgent: Agent | null;
}

/** An audit timestamp (epoch seconds) the way the agent profile shows times. */
const when = (ts?: number) => formatTimeAgoShort(ts ? ts * 1000 : null);

/**
 * A cloud placement's secrets as the hub holds them: each value's name, when it was last written
 * and last placed on the machine, and the connections the machine may use. Names only — a value
 * never reaches this page. "Use mine" re-copies this computer's value (a rotation; the hub
 * re-places it on a running machine); Revoke takes a connection back. The hub page has no computer behind it:
 * no readiness, no "Use mine" and no "Renew key" there.
 */
export function AgentPlaceSecrets({ project, deployment, mainAgent }: AgentPlaceSecretsProps) {
  const { t } = useLingui();
  const hub = isHubOnly();
  const [inventory, setInventory] = useState<DeploymentSecretsInventory | null>(null);
  const [readiness, setReadiness] = useState<AgentReadiness | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  // "Override here": the credential being typed for this deployment only, and its values until saved.
  const [overriding, setOverriding] = useState<string | null>(null);
  const [typed, setTyped] = useState<Record<string, string>>({});

  const load = useCallback(async () => {
    const [held, ready] = await Promise.all([
      deployment.secretsInventory(),
      hub ? null : project.readiness(deployment.id, deployment.main_agent_id),
    ]);
    setInventory(held);
    setReadiness(ready);
  }, [project, deployment, hub]);

  useEffect(() => {
    load().catch((e) =>
      notify.error({ title: t`Could not read this machine's secrets`, message: errorMessage(e, ''), forceToast: true }),
    );
  }, [load, t]);

  const act = async (key: string, run: () => Promise<unknown>) => {
    setBusy(key);
    try {
      await run();
      await load();
    } catch (e) {
      notify.error({ title: t`Could not change ${key}`, message: errorMessage(e, t`It failed.`), forceToast: true });
    } finally {
      setBusy(null);
    }
  };

  if (!inventory) return <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />;

  // The credentials this deployment's agent requires, each on the project's value or overridden here.
  const required: DeclaredCredential[] = hub
    ? requiredCredentials(mainAgent?.requirements)
    : (readiness?.items ?? [])
        .filter((i) => i.requirement.kind === 'credential')
        .map((i) => ({ name: i.requirement.name, vars: i.vars.length > 0 ? i.vars : i.requirement.vars }));
  const overrides = overrideRows(required, inventory);
  // Values the hub makes (a read-only cloud key that expires): they get a "Renew key" instead of "Use mine".
  const hubMade = new Set(
    hub
      ? requiredCredentials(mainAgent?.requirements?.filter((r) => r.hub_made)).flatMap((c) => c.vars)
      : (readiness?.items ?? [])
          .filter((i) => i.requirement.kind === 'credential' && i.requirement.hub_made)
          .flatMap((i) => (i.vars.length > 0 ? i.vars : i.requirement.vars)),
  );

  // A required credential's own row tells its value; the rest of what the hub holds gets rows of its own.
  const covered = new Set(overrides.flatMap((row) => row.vars));
  const loose = inventory.secrets.filter((row) => !covered.has(row.name));
  const writtenOf = (vars: string[]) => inventory.secrets.find((row) => vars.includes(row.name));
  const story = (row?: DeploymentSecretsInventory['secrets'][number]) =>
    row && [t`written ${when(row.written)}`, row.placed && `${row.placed.event} ${when(row.placed.ts)}`];

  const small = (label: string, key: string, run: () => Promise<unknown>, testId: string) => (
    <Button size="sm" variant="ghost" disabled={busy !== null} onClick={() => void act(key, run)} data-testid={testId}>
      {busy === key && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
      {label}
    </Button>
  );

  const editor = (row: OverrideRow) => (
    <div className="flex flex-wrap items-center gap-2">
      {row.vars.map((v) => (
        <Input
          key={v}
          type="password"
          autoComplete="off"
          className="h-8 w-64 font-mono text-xs"
          placeholder={v}
          aria-label={v}
          title={t`Write-only: it cannot be shown again.`}
          value={typed[v] ?? ''}
          onChange={(e) => setTyped((prev) => ({ ...prev, [v]: e.target.value }))}
          data-testid={`agent-place-override-value-${v}`}
        />
      ))}
      {small(
        t`Save`,
        row.name,
        async () => {
          const held = new Set(inventory.secrets.map((x) => x.name));
          const values = row.vars.filter((v) => (typed[v] ?? '').length > 0);
          await Promise.all(values.map((v) => deployment.setOverride(v, typed[v], held.has(v))));
          setTyped({});
          setOverriding(null);
        },
        `agent-place-override-save-${row.name}`,
      )}
      {!hub &&
        small(
          t`Use mine`,
          row.name,
          async () => {
            await credentialsService.useMine(deployment.id, row.vars);
            setOverriding(null);
          },
          `agent-place-secret-rotate-${row.name}`,
        )}
      {row.overridden &&
        small(
          // One the hub makes has no project value under it: without it here, the next deploy makes a new key.
          row.vars.some((v) => hubMade.has(v)) ? t`Delete` : t`Reset to project`,
          row.name,
          async () => {
            await Promise.all(row.vars.map((v) => deployment.resetToProject(v)));
            setOverriding(null);
          },
          `agent-place-reset-${row.name}`,
        )}
      <Button size="sm" variant="ghost" onClick={() => setOverriding(null)}>
        <Trans>Cancel</Trans>
      </Button>
    </div>
  );

  const renew = (name: string) =>
    !hub && small(t`Renew key`, name, () => deployment.renewMonitorKey(), `agent-place-secret-renew-${name}`);

  return (
    <SettingsGroup title={<Trans>Credentials</Trans>} testId="agent-place-secrets">
      {readiness && !readiness.ready && (
        <div className="p-3">
          <DeploymentSecretsGate
            project={project}
            deployment={deployment}
            readiness={readiness}
            onChange={(next) => {
              // The gate already re-asked readiness; only what the hub holds is re-read.
              setReadiness(next);
              void deployment.secretsInventory().then(setInventory);
            }}
          />
        </div>
      )}
      {overrides.map((row) => {
        const made = row.vars.some((v) => hubMade.has(v));
        return (
          <SettingsLine
            key={row.name}
            label={
              <span className="font-mono text-xs" title={row.vars.join(', ')}>
                {row.name}
              </span>
            }
            sub={[
              made ? t`Made by Flowpad` : row.overridden ? t`Set for this deployment` : t`Project value`,
              ...(story(writtenOf(row.vars)) ?? []),
            ]
              .filter(Boolean)
              .join(', ')}
            below={overriding === row.name && editor(row)}
            testId={`agent-place-credential-${row.name}`}
          >
            {made && renew(row.name)}
            {overriding !== row.name && (
              <Button
                size="sm"
                variant="ghost"
                disabled={busy !== null}
                onClick={() => setOverriding(row.name)}
                data-testid={`agent-place-override-open-${row.name}`}
              >
                <Trans>Change</Trans>
              </Button>
            )}
          </SettingsLine>
        );
      })}
      {loose.map((row) => (
        <SettingsLine
          key={row.name}
          label={<span className="font-mono text-xs">{row.name}</span>}
          sub={[hubMade.has(row.name) && t`Made by Flowpad`, ...(story(row) ?? [])].filter(Boolean).join(', ')}
          testId={`agent-place-secret-${row.name}`}
        >
          {hubMade.has(row.name)
            ? renew(row.name)
            : !hub &&
              small(
                t`Use mine`,
                row.name,
                () => credentialsService.useMine(deployment.id, [row.name]),
                `agent-place-secret-rotate-${row.name}`,
              )}
        </SettingsLine>
      ))}
      {inventory.authorizations.map((row) => (
        <SettingsLine
          key={row.provider}
          label={channelLabel(row.provider)}
          sub={row.permissions.join(', ') || t`This machine may use your connection`}
          testId={`agent-place-authorization-${row.provider}`}
        >
          {small(t`Revoke`, row.provider, () => deployment.revoke(row.provider), `agent-place-revoke-${row.provider}`)}
        </SettingsLine>
      ))}
      {overrides.length + loose.length + inventory.authorizations.length === 0 && readiness?.ready !== false && (
        <p className="px-3 py-2.5 text-sm text-muted-foreground">
          <Trans>It needs no credentials.</Trans>
        </p>
      )}
    </SettingsGroup>
  );
}
