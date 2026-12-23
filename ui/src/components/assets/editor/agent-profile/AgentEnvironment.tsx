import { useCallback, useEffect, useState } from 'react';
import { Loader2, Plus } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import { credentialsService, dataContext, type Agent, type Project } from '@sdk';

import { Button } from '@src/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@src/components/ui/dialog';
import { Input } from '@src/components/ui/input';
import { errorMessage } from '@src/lib/error-message';
import { notify } from '@src/notifications';

import { SettingsLine } from '@src/components/settings/settings-card';

import { type DeclaredCredential, placedOn, type Placed, projectCredentials, type SecretRow } from './project-secrets';
import type { AgentSecrets } from './use-agent-secrets';

interface AgentEnvironmentProps {
  agent: Agent;
  /** `useAgentSecrets(agent)`, held by the editor so the Settings tab's badge counts before it is opened. */
  secrets: AgentSecrets;
  /** Makes the agent require a credential of its project; absent where the agent is read-only. */
  onRequire?: (credential: DeclaredCredential) => Promise<boolean>;
}

/**
 * The agent's environment: one row per Credential it requires — set (and on how many of its machines), without a
 * value, or not declared by the project. A value is written here, never read. Shown on the hub page too.
 */
export function AgentEnvironment({ agent, secrets, onRequire }: AgentEnvironmentProps) {
  const { t } = useLingui();
  const hub = !dataContext.caps.localFiles;
  const { project, rows, setNames, reload } = secrets;
  const [placed, setPlaced] = useState<Record<string, Placed>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [editing, setEditing] = useState<string | null>(null);
  const [typed, setTyped] = useState<Record<string, string>>({});
  // After a value changed: which machines get it.
  const [changed, setChanged] = useState<{ name: string; vars: string[] } | null>(null);

  const readPlaced = useCallback(async () => {
    const cloud = (await agent.deployments()).filter((d) => !d.isLocal);
    return placedOn(rows ?? [], await Promise.all(cloud.map((d) => d.secretsInventory())));
  }, [agent, rows]);

  useEffect(() => {
    if (!rows || rows.length === 0) return;
    let alive = true;
    void readPlaced()
      .then((now) => alive && setPlaced(now))
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [readPlaced, rows]);

  /** Ask which machines get a new value. They are read again: the agent may have been deployed since this opened. */
  const askWhichMachines = async (row: SecretRow, vars: string[]) => {
    // Unread is not "none": asking once too often is better than a machine left on the old value.
    const now = await readPlaced().catch(() => null);
    if (now) setPlaced(now);
    if (!now || (now[row.name]?.of ?? 0) > 0) setChanged({ name: row.name, vars });
  };

  const act = async (key: string, run: () => Promise<unknown>) => {
    setBusy(key);
    try {
      await run();
      await reload();
    } catch (e) {
      notify.error({ title: t`Could not change ${key}`, message: errorMessage(e, t`It failed.`), forceToast: true });
    } finally {
      setBusy(null);
    }
  };

  const declare = (row: SecretRow) =>
    project &&
    act(row.name, () =>
      credentialsService.save({
        scope: 'project',
        project_id: project.id,
        manifest: {
          name: row.name,
          setup: t`Set the value in the agent's Settings, under Environment.`,
          vars: Object.fromEntries(row.vars.map((v) => [v, {}])),
        },
      }),
    );

  const save = (row: SecretRow) =>
    project &&
    act(row.name, async () => {
      const values = row.vars.filter((v) => (typed[v] ?? '').length > 0);
      await Promise.all(values.map((v) => project.setSecret(v, typed[v], setNames.has(v))));
      setTyped({});
      setEditing(null);
      if (values.length > 0) await askWhichMachines(row, values);
    });

  /** A variable the agent did not have: its value in the project's store, its credential, then the agent's need. */
  const add = async (name: string, value: string) => {
    if (!project || !onRequire) return;
    // The project may hold it already, for another of its agents.
    const held = await project.secretNames();
    await project.setSecret(name, value, held.includes(name));
    const declared = projectCredentials(await credentialsService.status(project.id));
    let credential = declared.find((c) => c.vars.includes(name));
    if (!credential) {
      credential = { name, vars: [name] };
      await credentialsService.save({
        scope: 'project',
        project_id: project.id,
        manifest: { name, setup: t`Set the value in the agent's Settings, under Environment.`, vars: { [name]: {} } },
      });
    }
    if (!(await onRequire(credential))) throw new Error(t`The agent could not be saved.`);
    await reload();
    await askWhichMachines({ ...credential, status: 'set' }, [name]);
  };

  const copyMine = (row: SecretRow) =>
    project &&
    act(row.name, async () => {
      const res = await project.secretsUseMine(row.vars);
      if (res.not_here.length > 0) {
        notify.warning({ title: t`Not on this computer`, message: res.not_here.join(', '), forceToast: true });
      }
      if (res.copied.length > 0) await askWhichMachines(row, res.copied);
    });

  const button = (label: string, row: SecretRow, run: () => void, testId: string, variant: 'ghost' | 'outline') => (
    <Button size="sm" variant={variant} disabled={busy !== null} onClick={run} data-testid={testId}>
      {label}
    </Button>
  );

  const rowFor = (row: SecretRow) => {
    const where = placed[row.name];
    const open = editing === row.name;
    const mine = (variant: 'ghost' | 'outline') =>
      !hub && button(t`Use mine`, row, () => void copyMine(row), `agent-env-use-mine-${row.name}`, variant);
    return (
      <SettingsLine
        key={row.name}
        testId={`agent-env-row-${row.name}`}
        label={
          <>
            <span className="font-mono text-xs" title={row.vars.join(', ')}>
              {row.name}
            </span>
            {row.status !== 'set' && (
              <span
                className="text-xs text-amber-500"
                title={
                  row.status === 'undeclared'
                    ? t`The agent requires it and this project does not declare it, so its machines start without it`
                    : undefined
                }
                data-testid={`agent-env-status-${row.name}`}
              >
                {row.status === 'missing' ? t`⚠ No value` : t`⚠ Not in this project`}
              </span>
            )}
          </>
        }
        below={
          open && (
            <div className="flex flex-wrap items-center gap-2">
              {row.vars.map((v) => (
                <Input
                  key={v}
                  type="password"
                  autoComplete="off"
                  className="h-8 w-72 font-mono text-xs"
                  placeholder={v}
                  aria-label={v}
                  title={t`Write-only: it cannot be shown again.`}
                  value={typed[v] ?? ''}
                  onChange={(e) => setTyped((prev) => ({ ...prev, [v]: e.target.value }))}
                  data-testid={`agent-env-value-${v}`}
                />
              ))}
              <Button
                size="sm"
                disabled={busy !== null || !row.vars.some((v) => typed[v])}
                onClick={() => void save(row)}
                data-testid={`agent-env-save-${row.name}`}
              >
                <Trans>Save</Trans>
              </Button>
              {row.status === 'set' && mine('outline')}
              <Button size="sm" variant="ghost" onClick={() => setEditing(null)}>
                <Trans>Cancel</Trans>
              </Button>
            </div>
          )
        }
      >
        {busy === row.name && <Loader2 className="h-3.5 w-3.5 animate-spin text-muted-foreground" />}
        {row.status === 'set' && (
          <span className="text-xs text-muted-foreground" data-testid={`agent-env-status-${row.name}`}>
            {!where || where.of === 0
              ? t`Set`
              : where.of === 1
                ? t`Set · on ${where.on} of 1 machine`
                : t`Set · on ${where.on} of ${where.of} machines`}
          </span>
        )}
        {row.status === 'undeclared'
          ? !hub && button(t`Declare`, row, () => void declare(row), `agent-env-declare-${row.name}`, 'outline')
          : !open &&
            (row.status === 'set' ? (
              button(t`Change`, row, () => setEditing(row.name), `agent-env-set-${row.name}`, 'ghost')
            ) : (
              <>
                {mine('ghost')}
                {button(t`Set value`, row, () => setEditing(row.name), `agent-env-set-${row.name}`, 'outline')}
              </>
            ))}
      </SettingsLine>
    );
  };

  return (
    <div className="flex flex-col divide-y rounded-md border" data-testid="agent-env">
      {rows ? (
        rows.map(rowFor)
      ) : (
        <div className="px-3 py-2.5">
          <Loader2 className="h-4 w-4 animate-spin text-muted-foreground" />
        </div>
      )}
      {rows && (
        <AddVariable
          first={rows.length === 0}
          taken={rows.flatMap((r) => r.vars)}
          onAdd={onRequire && project ? add : undefined}
        />
      )}
      {changed && project && (
        <MachinesDialog
          project={project}
          name={changed.name}
          vars={changed.vars}
          machines={placed[changed.name]?.of ?? 0}
          onClose={() => setChanged(null)}
        />
      )}
    </div>
  );
}

interface MachinesDialogProps {
  project: Project;
  name: string;
  vars: string[];
  /** How many the agent has; 0 when that could not be read. */
  machines: number;
  onClose: () => void;
}

/** A value changed: re-place it on every machine (paused ones at their next start), or only on new ones. */
export function MachinesDialog({ project, name, vars, machines, onClose }: MachinesDialogProps) {
  const { t } = useLingui();
  const [busy, setBusy] = useState(false);
  const pick = async (scope: 'all' | 'new') => {
    setBusy(true);
    try {
      await project.credentialsChanged(vars, scope);
      onClose();
    } catch (e) {
      notify.error({
        title: t`Could not update the machines`,
        message: errorMessage(e, t`It failed.`),
        forceToast: true,
      });
    } finally {
      setBusy(false);
    }
  };
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent data-testid="agent-env-machines-dialog">
        <DialogHeader>
          <DialogTitle>{t`New value for ${name}. Which machines get it?`}</DialogTitle>
          <DialogDescription>
            {machines === 0
              ? t`Its machines may have the old value. Paused ones get it when they next start.`
              : machines === 1
                ? t`1 machine has the old value. A paused one gets it when it next starts.`
                : t`${machines} machines have the old value. Paused ones get it when they next start.`}
          </DialogDescription>
        </DialogHeader>
        <DialogFooter className="gap-2">
          <Button
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() => void pick('new')}
            data-testid="agent-env-only-new"
          >
            <Trans>Only new machines</Trans>
          </Button>
          <Button size="sm" disabled={busy} onClick={() => void pick('all')} data-testid="agent-env-update-all">
            {machines === 0 ? t`Update all machines` : t`Update all machines (${machines})`}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

const VARIABLE_RE = /^[A-Za-z_][A-Za-z0-9_]*$/;

/** The last row: a variable of one's own, typed in place. */
function AddVariable({
  first,
  taken,
  onAdd,
}: {
  /** There is no variable yet: the row says so. */
  first: boolean;
  /** Variables listed already: changed on their own row. */
  taken: string[];
  onAdd?: (name: string, value: string) => Promise<void>;
}) {
  const { t } = useLingui();
  const [open, setOpen] = useState(false);
  const [name, setName] = useState('');
  const [value, setValue] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const close = () => {
    setOpen(false);
    setName('');
    setValue('');
    setError(null);
  };
  const save = async () => {
    const key = name.trim();
    if (!onAdd || busy || !key || !value) return;
    if (!VARIABLE_RE.test(key)) return setError(t`Letters, digits and _ only, not starting with a digit.`);
    if (taken.includes(key)) return setError(t`${key} is already in the list: change it there.`);
    setBusy(true);
    setError(null);
    try {
      await onAdd(key, value);
      close();
    } catch (e) {
      setError(errorMessage(e, t`It failed.`));
    } finally {
      setBusy(false);
    }
  };

  if (open)
    return (
      <form
        className="px-3 py-2.5"
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
        data-testid="agent-env-add-form"
      >
        <div className="flex flex-wrap items-center gap-2">
          <Input
            autoFocus
            autoComplete="off"
            className="h-8 min-w-32 flex-1 font-mono text-xs"
            placeholder={t`NAME`}
            aria-label={t`Name`}
            value={name}
            onChange={(e) => setName(e.target.value)}
            data-testid="agent-env-add-name"
          />
          <Input
            type="password"
            autoComplete="off"
            className="h-8 min-w-32 flex-1 font-mono text-xs"
            placeholder={t`Value`}
            aria-label={t`Value`}
            title={t`Write-only: it cannot be shown again.`}
            value={value}
            onChange={(e) => setValue(e.target.value)}
            data-testid="agent-env-add-value"
          />
          <Button size="sm" type="submit" disabled={busy || !name.trim() || !value} data-testid="agent-env-add-save">
            {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            <Trans>Save</Trans>
          </Button>
          <Button size="sm" type="button" variant="ghost" onClick={close} data-testid="agent-env-add-cancel">
            <Trans>Cancel</Trans>
          </Button>
        </div>
        {error && (
          <p className="mt-1.5 text-xs text-destructive" role="alert" data-testid="agent-env-add-error">
            {error}
          </p>
        )}
      </form>
    );

  const button = onAdd && (
    <Button size="sm" variant="ghost" onClick={() => setOpen(true)} data-testid="agent-env-add">
      <Plus className="h-4 w-4" />
      <Trans>Add variable</Trans>
    </Button>
  );
  if (first)
    return (
      <div className="flex min-h-12 items-center gap-3 px-3 py-2">
        <span className="min-w-0 flex-1 text-xs text-muted-foreground" data-testid="agent-env-empty">
          <Trans>No variables yet</Trans>
        </span>
        {button}
      </div>
    );
  return button ? <div className="px-1 py-1">{button}</div> : null;
}
