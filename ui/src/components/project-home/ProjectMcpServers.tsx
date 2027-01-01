import { Trans, useLingui } from '@lingui/react/macro';
import { Mcp, type McpServerStatus } from '@sdk';
import { DesktopTile, TileSection } from '@src/components/quick-create/QuickCreatePanel';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { cn } from '@src/lib/utils';
import { Plug } from 'lucide-react';
import { useEffect, useMemo, useState } from 'react';

/** Folder of an `mcp` asset's `mcp.json` — what its viewer (McpViewer) opens. */
function assetFolder(sourceFile: string): string {
  return sourceFile.replace(/\/mcp\.json$/, '');
}

/**
 * The project's MCP servers on Home, after Agents — one tile each: its name and
 * whether its credential is ready. A server whose key is missing says so on the
 * tile, so a broken one is visible before anyone runs an agent against it.
 */
export function ProjectMcpServers({ projectId }: { projectId: string }) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const [servers, setServers] = useState<McpServerStatus[]>([]);

  useEffect(() => {
    let live = true;
    Mcp.listForProject(projectId)
      .then((rows) => live && setServers(rows))
      .catch(() => live && setServers([]));
    return () => {
      live = false;
    };
  }, [projectId]);

  // What is broken first.
  const ordered = useMemo(
    () => [...servers].sort((a, b) => Number(a.state === 'ok') - Number(b.state === 'ok')),
    [servers],
  );

  if (servers.length === 0) return null;

  /** The chip and the hover text, per state. No chip for a server with nothing to unlock. */
  const describe = (s: McpServerStatus): { chip: string | null; tip: string } => {
    switch (s.state) {
      case 'ok':
        return s.credential
          ? { chip: t`Key ready`, tip: t`Uses the ${s.credential} credential` }
          : { chip: null, tip: s.target };
      case 'vault_sealed':
        return { chip: t`Vault locked`, tip: t`The ${s.credential} credential has no value here yet` };
      case 'unlinked':
        return { chip: t`Needs key`, tip: t`Uses variables no project credential declares` };
      case 'needs_credential':
        return { chip: t`Needs key`, tip: t`The ${s.credential} credential has no value here yet` };
    }
  };

  const open = (s: McpServerStatus) =>
    navigation.openDock(
      s.source === 'asset'
        ? DockPointer.forAssetEditor(Mcp.type, assetFolder(s.source_file))
        : DockPointer.forFile(s.source_file),
    );

  return (
    <div className="text-start" data-testid="project-home-mcp-servers">
      <TileSection title={<Trans>MCP servers</Trans>}>
        {ordered.map((s) => {
          const ready = s.state === 'ok';
          const { chip, tip } = describe(s);
          return (
            <div key={s.name} className="relative h-20 w-20" title={tip}>
              <DesktopTile
                Icon={Plug}
                label={s.name}
                onClick={() => open(s)}
                data-testid="project-mcp-tile"
                data-mcp-name={s.name}
                data-mcp-state={s.state}
              />
              {chip && (
                <span
                  className={cn(
                    'pointer-events-none absolute left-1/2 top-0 -translate-x-1/2 whitespace-nowrap rounded-full border px-1.5 text-[10px] leading-4',
                    ready
                      ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-700 dark:text-emerald-400'
                      : 'border-amber-500/50 bg-amber-500/15 text-amber-800 dark:text-amber-300',
                  )}
                  data-testid="project-mcp-credential-chip"
                >
                  {chip}
                </span>
              )}
            </div>
          );
        })}
      </TileSection>
    </div>
  );
}
