import type { ReactNode } from 'react';
import { useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { credentialsService, SecretScope, VaultAccess, type ActiveVault } from '@sdk';
import { useAfterPrimaryContent } from '@sdk/react/primary-content';
import { AccessState } from '@src/components/credentials/access-look';
import { CloudAccountRow } from '@src/components/credentials/CloudAccountRow';
import { SecretVaultPicker } from '@src/components/credentials/SecretVaultPicker';
import {
  useCloudDrivers,
  useCloudNews,
  useRefreshSecretManager,
  useSecretManager,
  useVaultAccess,
  useVaultNeeded,
} from '@src/components/credentials/use-secret-manager';
import { RemoveVault, useVaultAbout, useVaultLook, VaultIcon, VaultRow } from '@src/components/credentials/VaultRow';
import { Dialog, DialogContent, DialogTitle } from '@src/components/ui/dialog';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { Tooltip, TooltipContent, TooltipTrigger } from '@src/components/ui/tooltip';
import { useProjectLocation } from '@src/hooks/use-project-location';
import { cn } from '@src/lib/utils';

/** The pick that names this computer's own vault rather than one of the project's (`PICK_GLOBAL`). */
const OWN = 'global';

function Section({ title, children }: { title: ReactNode; children: ReactNode }) {
  return (
    <div className="border-t py-1" role="group">
      <div className="px-3 pb-0.5 pt-1 text-[11px] text-muted-foreground">{title}</div>
      {children}
    </div>
  );
}

/**
 * Footer chip: the secret manager in use here (the person's pick, else the project's default vault, else their own),
 * as its own mark, coloured while it can be read, with a dot when it needs the person. It opens the project's vaults,
 * the person's own and the cloud accounts, each one row; a click on a vault uses it on this computer.
 */
export function SecretManagerChip() {
  const { t } = useLingui();
  const started = useAfterPrimaryContent();
  const { project } = useProjectLocation();
  const projectId = project?.id ? String(project.id) : null;
  const { data, isSuccess } = useSecretManager(projectId, { enabled: started });
  const { rows, active, global: own } = data;
  const refresh = useRefreshSecretManager();
  const clouds = useCloudDrivers();
  useCloudNews();
  useVaultAccess(projectId, active, started && !active?.access);
  const { place } = useVaultAbout(active);
  const look = useVaultLook(active, useVaultNeeded(active));
  const [open, setOpen] = useState(false);
  const [tip, setTip] = useState(false);
  const [adding, setAdding] = useState(false);
  const [removing, setRemoving] = useState<ActiveVault | null>(null);

  if (!projectId || !isSuccess) return null;

  const word = look.state === AccessState.WAITING ? t`Waiting for you` : look.word;
  const label = active ? [active.manager_title, place, word].filter(Boolean).join(' · ') : t`No secret manager`;
  const inUse = (row: ActiveVault) =>
    active?.name === row.name && (active.scope === SecretScope.GLOBAL) === (row.scope === SecretScope.GLOBAL);
  /** Use `row` on this computer. The project's own choice is not a pick: choosing it goes back to it. */
  const pickHere = async (row: ActiveVault) => {
    const itself = rows.length ? row.is_default : true;
    if (inUse(row) && (itself || active?.picked)) return;
    await credentialsService.setVaultPick(projectId, itself ? '' : row.scope === SecretScope.GLOBAL ? OWN : row.name);
    await refresh();
  };
  const vaultRow = (row: ActiveVault) => (
    <VaultRow
      key={`${row.scope}-${row.name}`}
      projectId={projectId}
      vault={row}
      siblings={rows.length}
      check={{ on: inUse(row), pick: () => void pickHere(row) }}
      onRemove={() => {
        setOpen(false);
        setRemoving(row);
      }}
      testId={row.scope === SecretScope.GLOBAL ? 'secret-manager-row-global' : `secret-manager-row-${row.name}`}
    />
  );
  const pickedHere = (mine: boolean) => active?.picked && (active.scope === SecretScope.GLOBAL) === mine;

  return (
    <>
      <Popover open={open} onOpenChange={setOpen}>
        {/* Not over the open menu: it would also take the Escape that closes the menu. */}
        <Tooltip open={tip && !open} onOpenChange={setTip}>
          <TooltipTrigger asChild>
            <PopoverTrigger asChild>
              <button
                type="button"
                data-testid="footer-secret-manager-chip"
                data-manager={active?.vault.manager}
                data-access={active ? (active.access?.state ?? VaultAccess.UNKNOWN) : undefined}
                data-state-shown={active ? look.state : undefined}
                data-scope={active?.scope}
                aria-label={label}
                className={cn(
                  'relative flex shrink-0 items-center rounded-sm border border-transparent px-1.5 text-[10px] hover:bg-accent',
                  !active && 'text-muted-foreground',
                )}
              >
                <VaultIcon vault={active} className="h-3 w-3" />
                {active && look.asks && (
                  <span
                    className="absolute -top-0.5 end-0 h-1.5 w-1.5 rounded-full bg-amber-500"
                    data-testid="secret-manager-asks"
                  />
                )}
              </button>
            </PopoverTrigger>
          </TooltipTrigger>
          <TooltipContent side="top">
            {active && look.waits ? (
              <>
                <Trans>{active.manager_title} is locked</Trans> ·{' '}
                <span className="text-amber-600 dark:text-amber-400">{look.waits}</span>
              </>
            ) : (
              label
            )}
          </TooltipContent>
        </Tooltip>
        <PopoverContent
          align="end"
          collisionPadding={8}
          className="max-h-[var(--radix-popover-content-available-height)] w-[448px] max-w-[calc(100vw-1rem)] overflow-y-auto p-0"
          data-testid="secret-manager-picker"
        >
          <div className="px-3 py-2 text-xs font-semibold">
            <Trans>Secret manager</Trans>
          </div>
          {rows.length > 0 && (
            <Section title={pickedHere(false) ? <Trans>Project · used on this computer</Trans> : <Trans>Project</Trans>}>
              {rows.map(vaultRow)}
            </Section>
          )}
          {own && (
            <Section title={pickedHere(true) && rows.length ? <Trans>Me · used on this computer</Trans> : <Trans>Me</Trans>}>
              {vaultRow(own)}
            </Section>
          )}
          {clouds.length > 0 && (
            <Section title={<Trans>Cloud</Trans>}>
              {clouds.map((driver) => (
                <CloudAccountRow key={String(driver.id)} projectId={projectId} driver={driver} slot />
              ))}
            </Section>
          )}
          <button
            type="button"
            data-testid="secret-manager-add"
            onClick={() => {
              setOpen(false);
              setAdding(true);
            }}
            className="flex w-full border-t px-3 py-1.5 text-xs text-primary hover:bg-accent"
          >
            <Trans>+ Add vault</Trans>
          </button>
        </PopoverContent>
      </Popover>
      {removing && <RemoveVault projectId={projectId} vault={removing} onClose={() => setRemoving(null)} />}
      <Dialog open={adding} onOpenChange={setAdding}>
        <DialogContent className="w-[480px] p-5" data-testid="secret-manager-add-dialog">
          <DialogTitle className="sr-only">
            <Trans>Add vault</Trans>
          </DialogTitle>
          <SecretVaultPicker
            projectId={projectId}
            own={{ current: own }}
            onCancel={() => setAdding(false)}
            onDone={() => {
              setAdding(false);
              void refresh();
            }}
          />
        </DialogContent>
      </Dialog>
    </>
  );
}
