import { Trans } from '@lingui/react/macro';
import { useQuery } from '@tanstack/react-query';
import { Download, KeyRound, Webhook, type LucideIcon } from 'lucide-react';
import { useMemo, type ReactNode } from 'react';
import { AgentPlugin, dataContext, Project, type PluginPartKind, type PublishedPlugin } from '@sdk';

import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { InstallButton } from '@src/components/install/InstallButton';
import { openInstallRequest } from '@src/components/install/install-request-store';
import { ItemChip } from '@src/components/items/ItemCard';
import {
  counted,
  keyWords,
  partIcon,
  partName,
  startsItself,
  startsWords,
  TargetIcon,
  targetName,
  TARGETS,
  when,
} from '@src/components/project-plugins/plugin-words';
import { Button } from '@src/components/ui/button';
import { ScreenLoading } from '@src/components/ui/screen-loading';
import { CopyableCommand } from '@src/components/version-popover/version-popover';

const KINDS: PluginPartKind[] = ['skill', 'mcp', 'subagent', 'command'];

/** A released plugin as the person who may install it reads it: how to get it in their agent, what they get, what it
 *  asks for and what starts by itself. One page on the hub and the desktop; only Install differs, because the hub
 *  hands it to the person's desktop. */
export function PublishedPluginView({ typeid, notFound }: { typeid: string; notFound: ReactNode }) {
  const { data: row, isLoading } = useQuery({
    queryKey: ['published-asset', typeid],
    queryFn: () => Project.getPublishedAsset(typeid),
    retry: false,
  });
  const publisher = useMemo(() => (row ? new Project({ id: row.source_project_id }) : null), [row]);
  if (isLoading) return <ScreenLoading />;
  if (!row?.plugin || !publisher) return notFound;
  const { plugin } = row;
  const Icon = iconForType(AgentPlugin.type);
  return (
    <>
      <header className="flex items-start gap-3" data-testid="discover-plugin-header">
        <span className="grid h-11 w-11 shrink-0 place-items-center rounded-lg bg-muted text-foreground/80">
          <Icon className="h-5 w-5" />
        </span>
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="truncate text-xl font-semibold tracking-tight">{plugin.name}</h1>
            <ItemChip>{plugin.version}</ItemChip>
          </div>
          <p className="mt-0.5 flex flex-wrap items-center gap-x-3 gap-y-1 text-xs text-muted-foreground">
            <span>
              <Trans>Plugin</Trans>
            </span>
            <span>{plugin.repo}</span>
            {plugin.author && (
              <span>
                <Trans>by {plugin.author}</Trans>
              </span>
            )}
            <span>
              <Trans>Released {when(plugin.released_at)}</Trans>
            </span>
          </p>
          {plugin.description && (
            <p className="mt-2 text-sm">
              <bdi>{plugin.description}</bdi>
            </p>
          )}
        </div>
        {dataContext.caps.localFiles ? (
          <Button size="sm" onClick={() => openInstallRequest(row)} data-testid="install-button">
            <Download />
            <Trans>Install</Trans>
          </Button>
        ) : (
          <InstallButton project={publisher} typeid={typeid} name={plugin.name} />
        )}
      </header>
      <InYourAgent commands={plugin.commands} />
      <WhatYouGet plugin={plugin} />
      {plugin.notes && (
        <Titled title={<Trans>New in {plugin.version}</Trans>}>
          <p dir="auto" className="whitespace-pre-line text-sm leading-6" data-testid="discover-plugin-notes">
            {plugin.notes}
          </p>
        </Titled>
      )}
    </>
  );
}

function Titled({ title, children }: { title: ReactNode; children: ReactNode }) {
  return (
    <section>
      <h2 className="mb-2 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">{title}</h2>
      {children}
    </section>
  );
}

function InYourAgent({ commands }: { commands: PublishedPlugin['commands'] }) {
  return (
    <Titled title={<Trans>In your agent</Trans>}>
      <ul
        className="flex flex-col divide-y rounded-lg border border-border bg-card"
        data-testid="discover-plugin-commands"
      >
        {TARGETS.filter((target) => commands[target]?.length).map((target) => (
          <li key={target} className="flex items-start gap-3 px-3 py-2.5" data-testid={`discover-plugin-${target}`}>
            <span className="flex w-32 shrink-0 items-center gap-2 pt-1 text-sm font-medium">
              <TargetIcon target={target} />
              {targetName(target)}
            </span>
            <span className="flex min-w-0 flex-1 flex-col gap-1.5">
              {commands[target]?.map((command) => (
                <CopyableCommand key={command} command={command} />
              ))}
            </span>
          </li>
        ))}
      </ul>
    </Titled>
  );
}

function WhatYouGet({ plugin }: { plugin: PublishedPlugin }) {
  const starts = plugin.parts.filter(startsItself);
  return (
    <Titled title={<Trans>What you get</Trans>}>
      <ul
        className="flex flex-col divide-y rounded-lg border border-border bg-card"
        data-testid="discover-plugin-parts"
      >
        {KINDS.map((kind) => {
          const parts = plugin.parts.filter((part) => part.kind === kind);
          if (!parts.length) return null;
          return (
            <Row key={kind} Icon={partIcon(kind)} label={counted(kind, parts.length)}>
              {parts.map((part, i) => (
                <span key={part.name}>
                  {i > 0 && ', '}
                  {part.host ? (
                    <Trans>
                      {part.name}, at {part.host}
                    </Trans>
                  ) : (
                    partName(part)
                  )}
                </span>
              ))}
            </Row>
          );
        })}
        {plugin.asks.length > 0 && (
          <Row Icon={KeyRound} label={<Trans>It asks for</Trans>}>
            <Trans>Your own {plugin.asks.map(keyWords).join(', ')}</Trans>
          </Row>
        )}
        {starts.length > 0 && (
          <Row Icon={Webhook} label={<Trans>It runs by itself</Trans>}>
            {starts.map(startsWords).join(' · ')}
          </Row>
        )}
      </ul>
    </Titled>
  );
}

function Row({ Icon, label, children }: { Icon: LucideIcon; label: ReactNode; children: ReactNode }) {
  return (
    <li className="flex items-center gap-3 px-3 py-2 text-sm">
      <Icon className="h-4 w-4 shrink-0 text-muted-foreground" />
      <span className="w-32 shrink-0 font-medium">{label}</span>
      <span className="min-w-0 flex-1 text-xs text-muted-foreground">{children}</span>
    </li>
  );
}
