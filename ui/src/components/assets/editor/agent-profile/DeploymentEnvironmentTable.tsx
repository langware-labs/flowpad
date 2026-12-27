/**
 * The deploy dialogs' Environment table: one row per value the machine needs — name and type from the agent's
 * declared requirements, and where its value comes from (typed here, or a key in a secret manager) — and one per
 * connection, made right here. Shared by the cloud machine dialog and "Your own machine".
 */
import { useEffect, useState } from 'react';
import { Trans } from '@lingui/react/macro';
import { Deployment, type AgentRequirement } from '@sdk';

import { Button } from '@src/components/ui/button';

import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@src/components/ui/tooltip';
import { ConnectHere, connectionName } from './ConnectHere';
import { SetValuePanel, ValueSource } from './SetValuePanel';
import type { SignIn } from './use-environment-needs';

/** A value named by where it lives instead of typed: the project's vault and the key in it. */
export interface EnvRef {
  vault: string;
  key: string;
}

/** One row of the table: a variable the machine reads, and the credential it belongs to. */
export interface EnvRow {
  credential: string;
  variable: string;
  kind: AgentRequirement['kind'];
  optional: boolean;
  /** The hub makes this value at Launch (a read-only cloud key), unless the person brings their own. */
  hubMade: boolean;
}

/** The rows: a credential contributes each variable it reads, a bare variable itself. Permissions and tools are no row. */
export function envRows(needs: AgentRequirement[]): EnvRow[] {
  return needs.flatMap((need) => {
    if (need.kind === 'variable')
      return [
        {
          credential: need.name,
          variable: need.name,
          kind: need.kind,
          optional: need.optional,
          hubMade: need.hub_made,
        },
      ];
    if (need.kind === 'credential')
      return need.vars.map((variable) => ({
        credential: need.name,
        variable,
        kind: need.kind,
        optional: need.optional,
        hubMade: need.hub_made,
      }));
    return [];
  });
}

/** `{credential: {variable: {vault, key}}}` for the deploy request; undefined when nothing was named. */
export function referencedValues(rows: EnvRow[], refs: Record<string, EnvRef>) {
  const out: Record<string, Record<string, EnvRef>> = {};
  for (const row of rows) {
    const ref = refs[row.variable];
    if (ref) (out[row.credential] ??= {})[row.variable] = ref;
  }
  return Object.keys(out).length ? out : undefined;
}

/** Whether the hub makes the caller's read-only cloud key (asked once; false until it answers). */
export function useHubMakesCloudKey(): boolean {
  const [makes, setMakes] = useState(false);
  useEffect(() => {
    let alive = true;
    void Deployment.hubMakesCloudKey().then((answer) => alive && setMakes(answer));
    return () => {
      alive = false;
    };
  }, []);
  return makes;
}

export function DeploymentEnvironmentTable({
  rows,
  signIns,
  onConnected,
  typed,
  refs,
  savedInProject,
  projectId,
  disabled,
  madeAtLaunch,
  canMakeKey,
  onOwnKey,
  onHubKey,
  onTyped,
  onRef,
}: {
  rows: EnvRow[];
  signIns: SignIn[];
  /** A connection was made here: what is needed is read again. */
  onConnected: () => void;
  typed: Record<string, string>;
  refs: Record<string, EnvRef>;
  /** Variables the project holds a value for: the machine gets it unless one is set here. */
  savedInProject: ReadonlySet<string>;
  projectId: string;
  disabled: boolean;
  /** Rows whose value the hub makes at Launch. */
  madeAtLaunch: (row: EnvRow) => boolean;
  /** The hub makes the caller's key (its own team only); anyone else sets a key of their own cloud. */
  canMakeKey: boolean;
  /** The person brings their own value for a row the hub would have made. */
  onOwnKey: (variable: string) => void;
  /** The person goes back to the key the hub makes: their own value for the row is dropped. Absent: no way back. */
  onHubKey?: (variable: string) => void;
  /** A value typed directly (`''` clears it). Setting one clears the row's reference, and the other way round. */
  onTyped: (variable: string, value: string) => void;
  onRef: (variable: string, ref: EnvRef | null) => void;
}) {
  const [editing, setEditing] = useState<EnvRow | null>(null);
  if (rows.length + signIns.length === 0) return null;
  if (editing) {
    return (
      <div className="mt-1 border-t pt-3">
        <SetValuePanel
          row={editing}
          projectId={projectId}
          typed={typed[editing.variable] ?? ''}
          ref_={refs[editing.variable] ?? null}
          onCancel={() => setEditing(null)}
          onSave={(value) => {
            if (value.mode === ValueSource.Direct) {
              onRef(editing.variable, null);
              onTyped(editing.variable, value.value);
            } else {
              onTyped(editing.variable, '');
              onRef(editing.variable, value.ref);
            }
            setEditing(null);
          }}
        />
      </div>
    );
  }
  return (
    <table className="w-full text-xs" data-testid="new-deployment-needs">
      <thead>
        <tr className="text-left text-muted-foreground">
          <th className="py-1 font-normal">
            <Trans>Name</Trans>
          </th>
          <th className="py-1 font-normal">
            <Trans>Type</Trans>
          </th>
          <th className="py-1 font-normal">
            <Trans>Value</Trans>
          </th>
        </tr>
      </thead>
      <tbody>
        {rows.map((row) => {
          const ref = refs[row.variable];
          const direct = !!typed[row.variable];
          const saved = savedInProject.has(row.variable);
          return (
            <tr key={`${row.credential}.${row.variable}`} className="border-t">
              <td className="max-w-[14rem] py-1.5 pe-4 font-mono">
                <TooltipProvider>
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <span className="block truncate" data-testid={`new-deployment-name-${row.variable}`}>
                        {row.variable}
                      </span>
                    </TooltipTrigger>
                    <TooltipContent>{row.variable}</TooltipContent>
                  </Tooltip>
                </TooltipProvider>
              </td>
              <td className="py-1.5 text-muted-foreground">
                {row.kind === 'credential' ? <Trans>credential</Trans> : <Trans>variable</Trans>}
                {row.optional ? <Trans> · optional</Trans> : <Trans> · required</Trans>}
              </td>
              <td className="py-1.5" data-testid={`new-deployment-value-${row.variable}`}>
                <div className="flex items-center gap-2">
                  {madeAtLaunch(row) ? (
                    <span className="flex flex-col gap-0.5">
                      <span>
                        <Trans>✓ Created when you publish · read-only · 30 days</Trans>
                      </span>
                      <button
                        type="button"
                        className="w-fit text-muted-foreground underline"
                        disabled={disabled}
                        onClick={() => onOwnKey(row.variable)}
                        data-testid={`new-deployment-own-key-${row.variable}`}
                      >
                        <Trans>Use my own key instead</Trans>
                      </button>
                    </span>
                  ) : ref ? (
                    <span className="font-mono">
                      {ref.vault} · {ref.key}
                    </span>
                  ) : direct ? (
                    <span className="text-muted-foreground">
                      <Trans>typed here</Trans>
                    </span>
                  ) : saved ? (
                    <span>
                      <Trans>✓ Saved in the project</Trans>
                    </span>
                  ) : (
                    <span className="text-muted-foreground">
                      <Trans>not set</Trans>
                    </span>
                  )}
                  {row.hubMade && canMakeKey && onHubKey && !madeAtLaunch(row) && (
                    <button
                      type="button"
                      className="text-muted-foreground underline"
                      disabled={disabled}
                      onClick={() => {
                        onTyped(row.variable, '');
                        onRef(row.variable, null);
                        onHubKey(row.variable);
                      }}
                      data-testid={`new-deployment-hub-key-${row.variable}`}
                    >
                      <Trans>Use the key made when you publish</Trans>
                    </button>
                  )}
                  {madeAtLaunch(row) ? null : (
                    <Button
                      size="sm"
                      variant="outline"
                      className="h-6 px-2 text-xs"
                      disabled={disabled}
                      onClick={() => setEditing(row)}
                      data-testid={`new-deployment-set-${row.variable}`}
                    >
                      {ref || direct || saved ? <Trans>Change</Trans> : <Trans>Set value</Trans>}
                    </Button>
                  )}
                </div>
              </td>
            </tr>
          );
        })}
        {signIns.map((signIn) => {
          const id = [signIn.connection, signIn.group].filter(Boolean).join('-');
          return (
            <tr key={id} className="border-t">
              <td className="max-w-[14rem] truncate py-1.5 pe-4">{connectionName(signIn)}</td>
              <td className="py-1.5 text-muted-foreground">
                <Trans>connection</Trans>
                {signIn.optional ? <Trans> · optional</Trans> : <Trans> · required</Trans>}
              </td>
              <td className="py-1.5" data-testid={`new-deployment-connection-${id}`}>
                <div className="flex items-center gap-2">
                  {signIn.connected ? (
                    <Trans>✓ Connected</Trans>
                  ) : (
                    <>
                      <span className="text-muted-foreground">
                        <Trans>not connected</Trans>
                      </span>
                      <ConnectHere
                        to={signIn}
                        variant="outline"
                        disabled={disabled}
                        testId={`new-deployment-connect-${id}`}
                        onGranted={onConnected}
                      />
                    </>
                  )}
                </div>
              </td>
            </tr>
          );
        })}
      </tbody>
    </table>
  );
}
