import { useState, type ReactNode } from 'react';
import { Trans } from '@lingui/react/macro';
import type { Project, StakeholderKind } from '@sdk';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuSub,
  DropdownMenuSubContent,
  DropdownMenuSubTrigger,
  DropdownMenuTrigger,
} from '@src/components/ui/dropdown-menu';
import { errorMessage } from '@src/lib/error-message';

/** A project a room or a person is attached to, as a small chip beside their name. */
export function StakeholderChip({ name }: { name: string }) {
  return (
    <span
      className="inline-flex shrink-0 items-center rounded-full border bg-muted/60 px-1.5 text-[10px] leading-4 text-muted-foreground"
      data-testid="stakeholder-project-chip"
    >
      {name}
    </span>
  );
}

interface StakeholderMenuProps {
  kind: StakeholderKind;
  entry: { channel: string; address: string; name?: string | null };
  /** Every project (the surface's own list: one subscription for all its menus). */
  projects: Project[];
  /** The project the surface is about (the conversation's): offered first. */
  projectId?: string | null;
  /** A person only: an untrusted one is trusted before they can be attached. */
  trusted?: boolean;
  onTrust?: () => Promise<void>;
  onOpenContact?: () => void;
  /** The menu's heading: logo, name, address. */
  heading: ReactNode;
  /** What opens the menu. */
  children: ReactNode;
  testId: string;
}

/**
 * The menu on a room chip or a participant's name: attach it to a project (the conversation's first,
 * or another), or detach it. A person is trusted first: only a trusted contact can be attached.
 */
export function StakeholderMenu({
  kind,
  entry,
  projects,
  projectId,
  trusted = true,
  onTrust,
  onOpenContact,
  heading,
  children,
  testId,
}: StakeholderMenuProps) {
  const [error, setError] = useState<string | null>(null);
  const here = projects.find((p) => p.id === projectId) ?? null;
  const others = projects.filter((p) => p.id !== projectId);
  const holds = (p: Project) => p.holdsStakeholder(kind, entry.channel, entry.address);
  const set = (p: Project, attached: boolean) => {
    setError(null);
    void p.setStakeholder(kind, entry, attached).catch((e) => setError(errorMessage(e, '')));
  };
  const item = (p: Project, key: string) =>
    holds(p) ? (
      <DropdownMenuItem key={key} onSelect={() => set(p, false)} data-testid={`${testId}-detach-${p.id}`}>
        <Trans>Detach from {p.displayName}</Trans>
      </DropdownMenuItem>
    ) : (
      <DropdownMenuItem
        key={key}
        disabled={!trusted}
        onSelect={() => set(p, true)}
        data-testid={`${testId}-attach-${p.id}`}
      >
        <Trans>Attach to {p.displayName}</Trans>
        {!trusted && (
          <span className="ms-auto text-[10px] text-yellow-600 dark:text-yellow-400">
            <Trans>trust first</Trans>
          </span>
        )}
      </DropdownMenuItem>
    );
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>{children}</DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-64" data-testid={`${testId}-menu`}>
        <DropdownMenuLabel className="flex items-center gap-2 text-xs font-normal text-muted-foreground">
          {heading}
        </DropdownMenuLabel>
        <DropdownMenuSeparator />
        {!trusted && onTrust && (
          // Kept open: the next step, Attach, is in this same menu.
          <DropdownMenuItem
            onSelect={(e) => {
              e.preventDefault();
              void onTrust();
            }}
            data-testid={`${testId}-trust`}
          >
            <Trans>Trust</Trans>
          </DropdownMenuItem>
        )}
        {here && item(here, 'here')}
        {others.length > 0 && (
          <DropdownMenuSub>
            <DropdownMenuSubTrigger disabled={!trusted} data-testid={`${testId}-other`}>
              {here ? <Trans>Attach to another project…</Trans> : <Trans>Attach to project…</Trans>}
            </DropdownMenuSubTrigger>
            <DropdownMenuSubContent className="max-h-72 overflow-y-auto">
              {others.map((p) => item(p, p.id ?? p.name))}
            </DropdownMenuSubContent>
          </DropdownMenuSub>
        )}
        {onOpenContact && (
          <DropdownMenuItem onSelect={onOpenContact} data-testid={`${testId}-open-contact`}>
            <Trans>Open contact</Trans>
          </DropdownMenuItem>
        )}
        {error && <p className="px-2 py-1.5 text-xs text-foreground">{error}</p>}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
