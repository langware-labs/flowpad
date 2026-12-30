import { memo, useCallback, useEffect, useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import { type FSEntry, fsManager } from '@sdk';
import { useFileWatch } from '@sdk/react/hooks';
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@src/components/ui/tooltip';
import { LOCAL_COMPUTE_NODE } from '@src/navigation/asset-doc-types';
import { normalizeAssetVfsPath } from '@src/navigation/asset-doc-pointer-grammar';
import { InfoRow } from '@src/tabs/provider-meta';
import { formatTimeAgo } from '@src/utils/format-time-ago';

/** The file's folder entry (its times), read again whenever the file changes on disk. */
function useFileEntry(path: string): FSEntry | null {
  const filePath = normalizeAssetVfsPath(path).entitySubPath;
  const [entry, setEntry] = useState<FSEntry | null>(null);
  const load = useCallback(() => void fsManager.getInfo(LOCAL_COMPUTE_NODE, filePath).then(setEntry), [filePath]);
  useEffect(load, [load]);
  useFileWatch(LOCAL_COMPUTE_NODE, filePath, load);
  return entry;
}

/** "Updated 2h ago · Viewed 1d ago" for the shown document; the exact times, and when it was created, on hover. */
export const DocTimes = memo(function DocTimes({ path, viewed }: { path: string; viewed: number | null }) {
  const { t, i18n } = useLingui();
  const entry = useFileEntry(path);
  const [, tick] = useState(0);
  useEffect(() => {
    const id = setInterval(() => tick((n) => n + 1), 30_000);
    return () => clearInterval(id);
  }, []);

  const created = entry?.created ? new Date(entry.created * 1000) : null;
  const updated = entry?.last_modified ? new Date(entry.last_modified * 1000) : null;
  const seen = viewed ? new Date(viewed) : null;
  const says = (at: Date | null, words: (ago: string) => string) => at && words(formatTimeAgo(at) ?? '');
  const label = [says(updated, (ago) => t`Updated ${ago}`), says(seen, (ago) => t`Viewed ${ago}`)]
    .filter(Boolean)
    .join(' · ');
  if (!label) return null;

  const row = (name: string, at: Date | null) =>
    at && <InfoRow label={name} value={`${i18n.date(at, { dateStyle: 'medium', timeStyle: 'short' })} · ${formatTimeAgo(at)}`} />;
  return (
    <TooltipProvider delayDuration={300}>
      <Tooltip>
        <TooltipTrigger asChild>
          <span className="cursor-default truncate text-xs text-muted-foreground" data-testid="doc-times">
            {label}
          </span>
        </TooltipTrigger>
        <TooltipContent side="bottom" align="start" data-testid="doc-times-details">
          {row(t`Created`, created)}
          {row(t`Updated`, updated)}
          {row(t`Viewed`, seen)}
        </TooltipContent>
      </Tooltip>
    </TooltipProvider>
  );
});
