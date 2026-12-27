import { CopyButton } from '@src/components/ui/copy-button';
import { ArrowDown, ArrowUp, Loader2, MessageSquare, Pin } from 'lucide-react';
import React, { useMemo, useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { PrefKey, type AgenticProcess } from '@sdk';
import { usePreference } from '@src/hooks/use-preference';
import { cn } from '@src/lib/utils';
import { useQuickSearchBy } from '@src/components/asset-counters/AssetItems';
import { Checkbox } from '@src/components/ui/checkbox';
import { Input } from '@src/components/ui/input';
import { useIsAdvanced } from '@src/components/view-mode';
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@src/components/ui/tooltip';
import { formatTimeAgoShort } from '@src/utils/format-time-ago';
import {
  normalizePromptText,
  useLibraryPromptsForProject,
} from '@src/components/prompt-library/useLibraryPromptsForProject';

export interface PromptEntry {
  absRow: number | null;
  text: string;
  time: string;
  source: 'annotation' | 'trace' | 'transcript';
}

interface PromptIndexPanelProps {
  prompts: PromptEntry[];
  onScrollToLine: (absRow: number) => void;
  /**
   * When provided (together with `projectId`), each item carries a pin
   * button: pin = save the item's text as a library Prompt mutually
   * cross-linked with this process; unpin = remove it from the library.
   */
  process?: AgenticProcess | null;
  /** Project scope for the library pin-state lookup. */
  projectId?: string | null;
}

/**
 * "System / Claude-machinery" prompts are XML-tag wrapper entries injected by the
 * harness rather than typed by the user — e.g. <task-notification>, <system-reminder>,
 * <local-command-stdout>. They are noise in the human prompt history, so the standard
 * list hides them. The advanced-only "Show all" toggle reveals them, where they're
 * marked with a SYS badge.
 *
 * A typed slash command is NOT one of these. `promptDisplay.ts` has already rendered
 * Claude's <command-…> envelope back to `/rca <args>` — and skipped the is_meta row
 * holding the expanded SKILL.md — before entries reach this panel, so the command
 * lands here as ordinary human text. That is display only; the transcript still
 * stores both rows verbatim.
 */
const SYSTEM_PROMPT_RE = /^\s*<([a-zA-Z][\w-]*)\b[^>]*>/;
export function isSystemPrompt(text: string): boolean {
  return SYSTEM_PROMPT_RE.test(text);
}

const promptSearchText = (p: PromptEntry) => p.text;

function formatTime(iso: string): string {
  try {
    const d = new Date(iso);
    return d.toLocaleTimeString(undefined, { hour: '2-digit', minute: '2-digit', second: '2-digit' });
  } catch {
    return iso;
  }
}

const PromptItem: React.FC<{
  entry: PromptEntry;
  onScrollToLine: (absRow: number) => void;
  /** Whether this item's text already exists in the prompt library. */
  isPinned?: boolean;
  /** Pin/unpin toggle — absent hides the pin button entirely. */
  onTogglePin?: () => Promise<void>;
}> = ({ entry, onScrollToLine, isPinned = false, onTogglePin }) => {
  const { t } = useLingui();
  const [expanded, setExpanded] = useState(false);
  const [pinBusy, setPinBusy] = useState(false);

  const handleClick = () => {
    setExpanded((v) => !v);
    if (entry.absRow !== null) {
      onScrollToLine(entry.absRow);
    }
  };

  const handleTogglePin = (e: React.MouseEvent) => {
    e.stopPropagation();
    if (!onTogglePin || pinBusy) return;
    setPinBusy(true);
    void onTogglePin().finally(() => setPinBusy(false));
  };

  const preview = entry.text.length > 80 ? entry.text.slice(0, 80) + '…' : entry.text;
  const system = isSystemPrompt(entry.text);

  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <div
          className={cn('group cursor-pointer rounded px-2 py-1.5 hover:bg-muted/50', system && 'opacity-60')}
          onClick={handleClick}
        >
          <div className="flex items-start gap-1.5">
            <span
              className={cn(
                'mt-0.5 shrink-0 text-[9px] font-bold uppercase',
                entry.source === 'annotation' && 'text-lime-400',
                entry.source === 'trace' && 'text-sky-400',
                entry.source === 'transcript' && 'text-amber-400',
              )}
            >
              {entry.source === 'annotation' ? 'A' : entry.source === 'trace' ? 'T' : 'P'}
            </span>
            <div className="min-w-0 flex-1">
              <div className="flex items-center justify-between gap-1">
                <span className="flex items-baseline gap-1 text-[10px] text-muted-foreground">
                  <span>{formatTime(entry.time)}</span>
                  <span className="text-muted-foreground/60">· {formatTimeAgoShort(entry.time)}</span>
                  {system && (
                    <span
                      className="rounded bg-muted px-1 text-[8px] font-bold uppercase tracking-wide text-muted-foreground/80"
                      title={t`Harness-generated entry (not typed by you)`}
                    >
                      <Trans>sys</Trans>
                    </span>
                  )}
                </span>
                <div className="flex items-center gap-1">
                  {entry.absRow !== null && (
                    <span className="shrink-0 text-[9px] text-muted-foreground/60">→ {entry.absRow}</span>
                  )}
                  {onTogglePin && (
                    <button
                      className={cn(
                        'shrink-0 rounded p-0.5 transition-opacity hover:bg-muted',
                        isPinned ? 'opacity-100' : 'opacity-0 group-hover:opacity-100 pointer-coarse:opacity-100',
                      )}
                      onClick={handleTogglePin}
                      title={isPinned ? t`Unpin — remove from prompt library` : t`Pin to prompt library`}
                      data-testid="prompt-index-pin"
                      aria-pressed={isPinned}
                    >
                      {pinBusy ? (
                        <Loader2 className="h-3 w-3 animate-spin text-muted-foreground" />
                      ) : (
                        <Pin
                          className={cn('h-3 w-3', isPinned ? 'fill-current text-lime-400' : 'text-muted-foreground')}
                        />
                      )}
                    </button>
                  )}
                  <CopyButton
                    value={entry.text}
                    className="shrink-0 rounded p-0.5 text-muted-foreground opacity-0 transition-opacity hover:bg-muted group-hover:opacity-100 pointer-coarse:opacity-100"
                    title={t`Copy prompt`}
                    stopPropagation
                  />
                </div>
              </div>
              {expanded ? (
                <pre className="mt-1 whitespace-pre-wrap break-words text-xs text-foreground">{entry.text}</pre>
              ) : (
                <p className="mt-0.5 text-xs text-foreground/80">{preview}</p>
              )}
            </div>
          </div>
        </div>
      </TooltipTrigger>
      <TooltipContent side="left" className="max-w-xs whitespace-pre-wrap break-words">
        {entry.text}
      </TooltipContent>
    </Tooltip>
  );
};

export const PromptIndexPanel: React.FC<PromptIndexPanelProps> = ({
  prompts,
  onScrollToLine,
  process = null,
  projectId,
}) => {
  const { t } = useLingui();
  const [sortDir, setSortDir] = usePreference<string>(PrefKey.PROMPT_SORT_DIR);
  const isAdvanced = useIsAdvanced();
  // Hide harness-generated XML entries by default; only the advanced view exposes
  // the "Show all" escape hatch. When not advanced, showAll stays false so the
  // standard list always filters them out.
  const [showAll, setShowAll] = useState(false);
  const [query, setQuery] = useState('');

  // Pin-from-history: library prompts keyed by normalized text. Disabled
  // (no query) when the host doesn't supply a process.
  const pinningEnabled = !!process && projectId !== undefined;
  const { byNormalizedText, refresh: refreshLibrary } = useLibraryPromptsForProject(
    pinningEnabled ? (projectId ?? null) : undefined,
  );

  const sortedPrompts = useMemo(() => {
    // `order` keys a row by its place in the full list, so searching never rebuilds the rows that stay.
    const copy = prompts.map((p, order) => ({ ...p, order }));
    copy.sort((a, b) => {
      const ta = Date.parse(a.time);
      const tb = Date.parse(b.time);
      const safeA = Number.isNaN(ta) ? 0 : ta;
      const safeB = Number.isNaN(tb) ? 0 : tb;
      return sortDir === 'asc' ? safeA - safeB : safeB - safeA;
    });
    return copy;
  }, [prompts, sortDir]);

  // System (XML) prompts are hidden unless the advanced "Show all" toggle is on.
  const effectiveShowAll = isAdvanced && showAll;
  const listedPrompts = useMemo(
    () => (effectiveShowAll ? sortedPrompts : sortedPrompts.filter((p) => !isSystemPrompt(p.text))),
    [sortedPrompts, effectiveShowAll],
  );
  const hiddenCount = sortedPrompts.length - listedPrompts.length;

  const visiblePrompts = useQuickSearchBy(promptSearchText, listedPrompts, query);

  return (
    <div className="flex flex-1 flex-col overflow-hidden">
      <div className="flex flex-wrap items-center gap-1.5 border-b px-3 py-2">
        <span className="flex items-center gap-1.5">
          <MessageSquare className="h-3.5 w-3.5 text-lime-400" />
          <span className="text-sm font-medium">
            <Trans>Prompts ({visiblePrompts.length})</Trans>
          </span>
        </span>
        <Input
          type="search"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder={t`Search…`}
          aria-label={t`Search prompts`}
          className="h-6 min-w-20 flex-1 px-2 text-xs md:text-xs"
          data-testid="prompt-index-search"
        />
        <div className="ms-auto flex items-center gap-2">
          {isAdvanced && (
            <label
              className="flex cursor-pointer select-none items-center gap-1 text-[10px] text-muted-foreground"
              title={t`Show harness-generated entries (SYS) hidden from the standard list`}
            >
              <Checkbox
                className="h-3 w-3"
                checked={showAll}
                onCheckedChange={(v) => setShowAll(v === true)}
                data-testid="prompt-index-show-all"
              />
              <span>
                <Trans>Show all</Trans>
                {hiddenCount > 0 ? ` (${hiddenCount})` : ''}
              </span>
            </label>
          )}
          <button
            type="button"
            title={
              sortDir === 'desc'
                ? t`Sort by time: newest first (click for oldest first)`
                : t`Sort by time: oldest first (click for newest first)`
            }
            className="inline-flex h-6 w-6 items-center justify-center rounded text-muted-foreground hover:bg-muted hover:text-foreground"
            onClick={() => setSortDir(sortDir === 'desc' ? 'asc' : 'desc')}
            data-testid="prompt-index-sort-time"
            aria-label={t`Sort prompts by time`}
          >
            {sortDir === 'desc' ? <ArrowDown className="h-3.5 w-3.5" /> : <ArrowUp className="h-3.5 w-3.5" />}
          </button>
        </div>
      </div>

      <div className="flex-1 overflow-y-auto p-1">
        {visiblePrompts.length === 0 ? (
          <p className="mt-4 px-2 text-center text-xs text-muted-foreground">
            {listedPrompts.length > 0 ? (
              <Trans>No matches</Trans>
            ) : isAdvanced && prompts.length > 0 ? (
              <Trans>Only harness entries here — enable “Show all” to view them.</Trans>
            ) : (
              <Trans>No prompts yet</Trans>
            )}
          </p>
        ) : (
          <TooltipProvider delayDuration={600}>
            <div className="flex flex-col gap-0.5">
              {visiblePrompts.map((entry) => {
                const pinProcess = pinningEnabled ? process : null;
                const pinnedPrompt = pinProcess
                  ? (byNormalizedText.get(normalizePromptText(entry.text)) ?? null)
                  : null;
                return (
                  <PromptItem
                    key={`${entry.time}-${entry.order}`}
                    entry={entry}
                    onScrollToLine={onScrollToLine}
                    isPinned={!!pinnedPrompt}
                    onTogglePin={
                      pinProcess
                        ? async () => {
                            if (pinnedPrompt) await pinProcess.unpinPrompt(pinnedPrompt.id);
                            else await pinProcess.pinPrompt(entry.text);
                            refreshLibrary();
                          }
                        : undefined
                    }
                  />
                );
              })}
            </div>
          </TooltipProvider>
        )}
      </div>
    </div>
  );
};
