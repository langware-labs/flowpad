import { i18n } from '@lingui/core';
import { msg, t } from '@lingui/core/macro';
import { AgenticProcess, GitWorkdir, shellQuote, type GitRevision, type GitStatus, type GitStatusFile } from '@sdk';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { useGitPush } from '@src/hooks/use-git-push';
import {
  ArrowDown,
  ArrowLeft,
  ArrowUp,
  Check,
  Eye,
  ExternalLink,
  FileMinus,
  FilePen,
  FilePlus,
  GitCommitHorizontal,
  GitBranch,
  type LucideIcon,
  PlusSquare,
  RefreshCw,
  RotateCcw,
  Trash2,
  Undo2,
  X,
} from 'lucide-react';
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Trans } from '@lingui/react/macro';
import { Button, buttonVariants } from '@src/components/ui/button';
import { ConfirmDialog } from '@src/components/ui/confirm-dialog';
import { CopyButton } from '@src/components/ui/copy-button';
import { cn } from '@src/lib/utils';
import { openExternal } from '@src/lib/open-external';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from '@src/components/ui/tooltip';
import { GitPushIcon } from '@src/components/status-bar/GitPushIcon';
import { GitFileDiffModal } from './GitFileDiffModal';
import type { MessageDescriptor } from '@lingui/core';
import { ContextWorkerToolbar } from '@src/components/workers/ContextWorkerToolbar';
import type { WorkerType } from '@src/components/workers/worker-types';
import { notify } from '@src/notifications';

interface GitPanelProps {
  computeNodeId: string;
  workdir: string;
  /** Called after a push so an outer owner (e.g. the footer) can refresh too. */
  onPushed?: () => void;
  /** Called after a review worker launches, so a dialog owner can close itself. */
  onReviewLaunched?: () => void;
}

const ReviewLaunchedContext = React.createContext<(() => void) | undefined>(undefined);

function statusColor(status: string): string {
  switch (status) {
    case 'A':
      return 'text-green-500';
    case 'M':
      return 'text-amber-500';
    case 'D':
      return 'text-red-500';
    case 'R':
      return 'text-blue-400';
    case '?':
      return 'text-muted-foreground';
    default:
      return 'text-muted-foreground';
  }
}

function basename(p: string): string {
  const parts = p.split('/');
  return parts[parts.length - 1] ?? p;
}

function dirname(p: string): string {
  const idx = p.lastIndexOf('/');
  return idx > 0 ? p.slice(0, idx) : '';
}

// ---------------------------------------------------------------------------
// Per-file action model — maps a file's status + the panel mode to an ordered
// list of actions. Standard = plain, non-technical labels; Advanced = full git
// ops. Every action carries a tooltip explaining what it does.
// ---------------------------------------------------------------------------

type GitMode = 'standard' | 'advanced';

interface GitAction {
  key: 'diff' | 'open' | 'discard' | 'stage' | 'unstage' | 'commit';
  label: string;
  tooltip: string;
  icon: LucideIcon;
  destructive?: boolean;
  // POST sub-path for backend mutations; absent for client-only actions.
  subpath?: 'discard-file' | 'stage-file' | 'unstage-file' | 'commit-file';
}

// Per-status copy/icon for the state-aware discard action. `default` covers
// every tracked-edit status (M/A/R/…) not given its own entry.
const UNDO_VARIANTS: Record<
  string,
  { standard: MessageDescriptor; advanced: MessageDescriptor; tooltip: MessageDescriptor; icon: LucideIcon }
> = {
  '?': {
    standard: msg`Remove`,
    advanced: msg`Discard (delete)`,
    tooltip: msg`Delete this new file — it isn't saved in git yet`,
    icon: Trash2,
  },
  D: {
    standard: msg`Bring back`,
    advanced: msg`Restore`,
    tooltip: msg`Restore this deleted file from the last commit`,
    icon: RotateCcw,
  },
  default: {
    standard: msg`Undo changes`,
    advanced: msg`Discard`,
    tooltip: msg`Restore this file to the last saved version — your edits will be lost`,
    icon: Undo2,
  },
};

// The panel's three buckets. `bucketOf` is the ONE place a status char maps to
// a bucket, and BUCKETS carries that bucket's chrome — so the summary chips and
// the file lists below are driven by a single table, in this order. (Row-level
// colour stays finer-grained: `statusColor` still gives a rename its own hue
// even though it buckets as a change.)
type BucketKey = 'new' | 'changed' | 'removed';

function bucketOf(status: string): BucketKey {
  if (status === '?' || status === 'A') return 'new';
  if (status === 'D') return 'removed';
  return 'changed';
}

const BUCKETS: { key: BucketKey; label: MessageDescriptor; icon: LucideIcon; tone: string }[] = [
  { key: 'new', label: msg`New`, icon: FilePlus, tone: 'border-green-500/40 bg-green-500/10 text-green-500' },
  { key: 'changed', label: msg`Changed`, icon: FilePen, tone: 'border-amber-500/40 bg-amber-500/10 text-amber-500' },
  { key: 'removed', label: msg`Removed`, icon: FileMinus, tone: 'border-red-500/40 bg-red-500/10 text-red-500' },
];

function actionsFor(file: GitStatusFile, mode: GitMode, readOnly = false): GitAction[] {
  const view: GitAction = {
    key: 'diff',
    label: t`View`,
    tooltip: t`View the changes in this file`,
    icon: Eye,
  };
  // Open the file itself in its editor; a removed file has nothing on disk.
  const open: GitAction | null =
    file.status === 'D'
      ? null
      : { key: 'open', label: t`Open`, tooltip: t`Open this file in its editor`, icon: ExternalLink };
  const lead = open ? [view, open] : [view];

  if (readOnly) return lead;

  // The state-aware "undo" action — same backend op (discard-file), but its
  // label/tooltip/icon read differently per status so it always says what it
  // will actually do. Keyed by status; non-'?'/'D' (M/A/R/…) fall through to
  // the generic "discard edits" variant.
  const u = UNDO_VARIANTS[file.status] ?? UNDO_VARIANTS.default;
  const undo: GitAction = {
    key: 'discard',
    // Resolved here so `GitAction.label`/`tooltip` stay plain strings — the
    // sibling actions below build theirs with `t`, and the render sites read
    // them directly.
    label: i18n._(mode === 'standard' ? u.standard : u.advanced),
    tooltip: i18n._(u.tooltip),
    icon: u.icon,
    destructive: true,
    subpath: 'discard-file',
  };

  const commit: GitAction = {
    key: 'commit',
    label: t`Commit`,
    tooltip: t`Commit just this file (no push)`,
    icon: GitCommitHorizontal,
    subpath: 'commit-file',
  };

  if (mode === 'standard') {
    return [...lead, commit, undo];
  }

  // Advanced — add stage/unstage (the row adds copy-path). Staged-ness is computed by the
  // backend from the porcelain X column (GitStatusFile.staged) — the UI never
  // infers git semantics from the status char.
  const staged = file.staged;
  const stageAction: GitAction = staged
    ? {
        key: 'unstage',
        label: t`Unstage`,
        tooltip: t`Remove this file from the next commit (git restore --staged)`,
        icon: PlusSquare,
        subpath: 'unstage-file',
      }
    : {
        key: 'stage',
        label: t`Stage`,
        tooltip: t`Include this file in the next commit (git add)`,
        icon: PlusSquare,
        subpath: 'stage-file',
      };
  return [...lead, stageAction, commit, undo];
}

/** Busy/error key for the panel-wide "Commit all" (never a real row path). */
const ALL_FILES = '\0all';

/** Path the backend operates on — renames display as "old → new"; act on new. */
function rawPath(path: string): string {
  return path.includes(' → ') ? path.split(' → ')[1] : path;
}

/** A 5×5 ghost icon-button with a bottom tooltip — the one button shape every
 *  row action (toolbar, confirm, cancel) uses. `tooltip` may be a node so the
 *  toolbar can render its label + description. */
const IconBtn: React.FC<{
  icon: LucideIcon;
  tooltip: React.ReactNode;
  onClick: () => void;
  disabled?: boolean;
  className?: string;
}> = ({ icon: Icon, tooltip, onClick, disabled, className }) => (
  <Tooltip>
    <TooltipTrigger asChild>
      <Button
        variant="ghost"
        size="sm"
        disabled={disabled}
        onClick={onClick}
        className={`h-5 w-5 p-0 ${className ?? 'text-muted-foreground hover:text-foreground'}`}
      >
        <Icon className="h-3.5 w-3.5" />
      </Button>
    </TooltipTrigger>
    <TooltipContent side="bottom" className="text-xs">
      {tooltip}
    </TooltipContent>
  </Tooltip>
);

// ---------------------------------------------------------------------------
// GitPanel
// Header chips beside the branch name: sync state, ↑ahead, ↓behind.
const HEADER_CHIP = 'shrink-0 rounded-full px-1.5 py-0.5 text-[9px] font-bold';

const HeaderChip: React.FC<{ title?: string; testId?: string; className?: string; children: React.ReactNode }> = ({
  title,
  testId,
  className = 'bg-muted text-muted-foreground',
  children,
}) => (
  <span title={title} data-testid={testId} className={`${HEADER_CHIP} ${className}`}>
    {children}
  </span>
);

// ---------------------------------------------------------------------------
// Review in a worker — the message menu's launch bar, with a git-review prompt.
// A commit hash reviews that commit; none reviews the uncommitted changes.
// ---------------------------------------------------------------------------

function reviewPrompt(commit?: string, file?: string): string {
  if (file)
    return commit
      ? `Review the changes to ${file} in commit ${commit} (git show ${commit} -- ${shellQuote(file)}).`
      : `Review the uncommitted changes to ${file} (git diff HEAD -- ${shellQuote(file)}).`;
  return commit
    ? `Review the changes in commit ${commit} (git show ${commit}).`
    : 'Review the uncommitted changes in this repo, staged and unstaged (git diff HEAD).';
}

const ReviewInWorker: React.FC<{ workdir: string; commit?: string; file?: string; testIdPrefix: string }> = ({
  workdir,
  commit,
  file,
  testIdPrefix,
}) => {
  const onLaunched = React.useContext(ReviewLaunchedContext);
  const launch = useCallback(
    async (workerType: WorkerType) => {
      try {
        await AgenticProcess.launch({
          workerType,
          workdir,
          launchPrompt: reviewPrompt(commit, file),
          enableAssistant: true,
        });
        onLaunched?.();
      } catch (err) {
        console.error('[GitPanel] review launch failed', err);
        notify.error({ title: t`Failed to start session` });
      }
    },
    [workdir, commit, file, onLaunched],
  );
  // Standard shape on every git surface: the last-used worker, the rest behind the chevron.
  return <ContextWorkerToolbar onLaunch={launch} mode="lastOpened" testIdPrefix={testIdPrefix} />;
};

// ---------------------------------------------------------------------------
// ↑N badge — click to list the commits it counts (hash + one-liner). Loaded on
// open, so the 5s status poll never pays for a `git log`.
// ---------------------------------------------------------------------------

const UnpushedCommitsBadge: React.FC<{
  git: GitWorkdir;
  workdir: string;
  ahead: number;
  onSelect: (commit: GitRevision) => void;
}> = ({ git, workdir, ahead, onSelect }) => {
  const [commits, setCommits] = useState<GitRevision[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async () => {
    setError(null);
    try {
      setCommits(await git.unpushedCommits());
    } catch (e) {
      setError(String(e));
    }
  }, [git]);

  return (
    <Popover onOpenChange={(open) => open && void load()}>
      <PopoverTrigger asChild>
        <button
          type="button"
          title={t`Show unpushed commits`}
          data-testid="git-panel-ahead"
          className={`${HEADER_CHIP} bg-green-500/20 text-green-500 hover:bg-green-500/30`}
        >
          ↑{ahead}
        </button>
      </PopoverTrigger>
      <PopoverContent align="start" className="w-96 p-0" data-testid="git-panel-ahead-commits">
        <div className="border-b px-3 py-1.5 text-xs font-medium">
          <Trans>Not pushed yet</Trans>
        </div>
        {error ? (
          <p className="px-3 py-2 text-xs text-red-500">{error}</p>
        ) : commits === null ? (
          <p className="px-3 py-2 text-xs text-muted-foreground">
            <Trans>Loading…</Trans>
          </p>
        ) : commits.length === 0 ? (
          <p className="px-3 py-2 text-xs text-muted-foreground">
            <Trans>No unpushed commits</Trans>
          </p>
        ) : (
          <ul className="py-1">
            {commits.map((c) => (
              <li
                key={c.hash}
                title={`${c.author} · ${new Date(c.date).toLocaleString()}`}
                className="flex items-center gap-1 pe-2"
              >
                <button
                  type="button"
                  onClick={() => onSelect(c)}
                  className="flex w-full min-w-0 items-baseline gap-2 px-3 py-1 text-start text-xs hover:bg-muted focus-visible:bg-muted"
                >
                  <span className="shrink-0 font-mono text-[10px] text-muted-foreground">{c.hash.slice(0, 7)}</span>
                  <span className="truncate">{c.message}</span>
                </button>
                <ReviewInWorker workdir={workdir} commit={c.hash} testIdPrefix={`git-review-${c.hash.slice(0, 7)}`} />
              </li>
            ))}
          </ul>
        )}
      </PopoverContent>
    </Popover>
  );
};

// ---------------------------------------------------------------------------

export const GitPanel: React.FC<GitPanelProps> = ({ computeNodeId, workdir, onPushed, onReviewLaunched }) => {
  const [data, setData] = useState<GitStatus | null>(null);
  const [loading, setLoading] = useState(true);
  // Row order within each bucket: by added or removed lines; null = git's order.
  const [sort, setSort] = useState<{ by: 'insertions' | 'deletions'; dir: 'desc' | 'asc' } | null>(null);
  // Click cycles that column: descending → ascending → off.
  const toggleSort = (by: 'insertions' | 'deletions') =>
    setSort((s) => (s?.by !== by ? { by, dir: 'desc' } : s.dir === 'desc' ? { by, dir: 'asc' } : null));
  const [initing, setIniting] = useState(false);
  const [initError, setInitError] = useState<string | null>(null);
  const { currentDock, navigation } = useDockNavigation();
  // One URL option carries the repo, commit and file together, so Back restores
  // the exact review and selecting another commit cannot retain a stale file.
  const review = useMemo(() => {
    try {
      const value = JSON.parse(currentDock?.options?.gitReview ?? 'null');
      return value?.workdir === workdir && value?.node === computeNodeId ? value : null;
    } catch {
      return null;
    }
  }, [currentDock?.options?.gitReview, workdir, computeNodeId]);
  const revision = typeof review?.revision === 'string' ? review.revision : undefined;
  const selectedFile =
    typeof review?.file?.path === 'string' && typeof review?.file?.status === 'string'
      ? (review.file as Pick<GitStatusFile, 'path' | 'status'>)
      : null;
  const openReview = useCallback(
    (commit?: string, file?: Pick<GitStatusFile, 'path' | 'status'>) => {
      navigation.setOption(
        'gitReview',
        commit || file ? JSON.stringify({ workdir, node: computeNodeId, revision: commit, file }) : null,
      );
    },
    [navigation, workdir, computeNodeId],
  );
  const selectFile = useCallback(
    (file: GitStatusFile) => openReview(revision, { path: file.path, status: file.status }),
    [openReview, revision],
  );
  const [fetchError, setFetchError] = useState<string | null>(null);
  const requestRef = useRef(0);
  const [settingUpstream, setSettingUpstream] = useState(false);
  const [upstreamError, setUpstreamError] = useState<string | null>(null);
  const [mode, setMode] = useState<GitMode>('standard');
  // Row currently awaiting destructive confirmation, keyed by `${path}::${key}`.
  const [confirmingKey, setConfirmingKey] = useState<string | null>(null);
  const [confirmingDiscardAll, setConfirmingDiscardAll] = useState(false);
  // Path of a row whose op is in flight, and a per-path inline error message.
  const [busyPath, setBusyPath] = useState<string | null>(null);
  const [rowError, setRowError] = useState<{ path: string; message: string } | null>(null);
  const mountedRef = useRef(true);

  // The one door to git — every op below goes through the SDK's GitWorkdir
  // (the client mirror of the backend GitRepo; logic stays backend-only).
  const git = useMemo(() => new GitWorkdir(workdir, computeNodeId), [workdir, computeNodeId]);

  const fetchStatus = useCallback(async () => {
    if (!computeNodeId || !workdir) return;
    const request = ++requestRef.current;
    try {
      const result = await git.getStatus({ lineCounts: true, ...(revision ? { revision } : {}) });
      if (mountedRef.current && request === requestRef.current) {
        setFetchError(null);
        setData(result ?? null);
        setLoading(false);
      }
    } catch (error) {
      if (mountedRef.current && request === requestRef.current) {
        setFetchError(String(error));
        setLoading(false);
      }
    }
  }, [computeNodeId, workdir, git, revision]);

  const { push, busy: pushing } = useGitPush(computeNodeId, workdir, () => {
    void fetchStatus();
    onPushed?.();
  });

  // Run one repo mutation keyed by a row path (or ALL_FILES), then refresh the
  // list and the outer status — a commit or discard moves the footer counts too.
  const runOp = useCallback(
    async (key: string, op: () => Promise<{ ok?: boolean; message?: string } | undefined>) => {
      setConfirmingKey(null);
      setBusyPath(key);
      setRowError(null);
      try {
        const result = await op();
        if (!mountedRef.current) return;
        if (result && result.ok === false) {
          setRowError({ path: key, message: result.message || 'Operation failed' });
        } else {
          void fetchStatus();
          onPushed?.();
        }
      } catch (e) {
        if (mountedRef.current) setRowError({ path: key, message: String(e) });
      } finally {
        if (mountedRef.current) setBusyPath(null);
      }
    },
    [fetchStatus, onPushed],
  );

  const runFileOp = useCallback(
    (file: GitStatusFile, subpath: NonNullable<GitAction['subpath']>) => {
      const path = rawPath(file.path);
      const ops = {
        'discard-file': () => git.discardFile(path, file.status),
        'stage-file': () => git.stageFile(path),
        'unstage-file': () => git.unstageFile(path),
        'commit-file': () => git.commitFile(path),
      } as const;
      return runOp(file.path, ops[subpath]);
    },
    [git, runOp],
  );

  const handleAction = useCallback(
    (file: GitStatusFile, action: GitAction) => {
      if (action.key === 'diff') {
        selectFile(file);
        return;
      }
      if (action.key === 'open') {
        navigation.openFile(`${workdir.replace(/\/+$/, '')}/${rawPath(file.path)}`);
        return;
      }
      if (!action.subpath) return;
      if (action.destructive) {
        // First click arms the inline confirm; the confirm button calls runFileOp.
        setConfirmingKey(`${file.path}::${action.key}`);
        return;
      }
      void runFileOp(file, action.subpath);
    },
    [runFileOp, selectFile, navigation, workdir],
  );

  useEffect(() => {
    mountedRef.current = true;
    setLoading(true);
    setData(null);
    setFetchError(null);
    void fetchStatus();
    const interval = revision
      ? undefined
      : setInterval(() => {
          void fetchStatus();
        }, 5000);
    return () => {
      mountedRef.current = false;
      clearInterval(interval);
    };
  }, [fetchStatus, revision]);

  const handleGitInit = useCallback(async () => {
    if (!workdir) return;
    setIniting(true);
    setInitError(null);
    try {
      const result = await git.init();
      if (!result.ok) {
        if (mountedRef.current) setInitError(result.message || 'git init failed');
      } else {
        if (mountedRef.current) {
          setLoading(true);
          void fetchStatus();
        }
      }
    } catch (e) {
      if (mountedRef.current) setInitError(String(e));
    } finally {
      if (mountedRef.current) setIniting(false);
    }
  }, [git, workdir, fetchStatus]);

  const renderFileRow = (f: GitStatusFile, i: number) => {
    const name = basename(f.path);
    const dir = dirname(f.path);
    const actions = actionsFor(f, mode, !!revision);
    const confirming = actions.find((a) => confirmingKey === `${f.path}::${a.key}`);
    const busy = busyPath === f.path;
    const err = rowError?.path === f.path ? rowError.message : null;
    return (
      <div key={`${f.path}-${i}`} className="group rounded hover:bg-muted/50">
        <div className="flex w-full items-center gap-2 px-2 py-1">
          <button
            className="flex min-w-0 flex-1 cursor-pointer items-center gap-2 text-start"
            onClick={() => selectFile(f)}
          >
            <span className={`shrink-0 text-[10px] font-bold ${statusColor(f.status)}`}>{f.status}</span>
            <div className="min-w-0 flex-1 truncate">
              <span className="text-xs font-medium">{name}</span>
              {dir && <span className="ms-1 text-[10px] text-muted-foreground">{dir}</span>}
            </div>
          </button>

          {confirming ? (
            // Inline confirm for a destructive action — replaces the toolbar.
            <div className="flex shrink-0 items-center gap-1">
              <span className="text-[10px] text-muted-foreground">{confirming.label}?</span>
              <IconBtn
                icon={Check}
                tooltip={<Trans>Confirm</Trans>}
                disabled={busy}
                className="text-red-500 hover:text-red-600"
                onClick={() => {
                  if (confirming.subpath) void runFileOp(f, confirming.subpath);
                }}
              />
              <IconBtn
                icon={X}
                tooltip={<Trans>Cancel</Trans>}
                className="text-muted-foreground"
                onClick={() => setConfirmingKey(null)}
              />
            </div>
          ) : (
            <>
              {/* +/- stats (hidden while the toolbar is revealed) */}
              <div className="flex shrink-0 items-center gap-0.5 text-[10px] group-hover:hidden">
                {f.insertions != null && f.insertions > 0 && <span className="text-green-500">+{f.insertions}</span>}
                {f.deletions != null && f.deletions > 0 && <span className="text-red-500">-{f.deletions}</span>}
              </div>
              {/* Action toolbar — revealed on hover */}
              <div className="hidden shrink-0 items-center gap-0.5 group-hover:flex">
                <ReviewInWorker
                  workdir={workdir}
                  commit={revision}
                  file={rawPath(f.path)}
                  testIdPrefix={`git-review-file-${i}`}
                />
                {actions.map((a) => (
                  <IconBtn
                    key={a.key}
                    icon={a.icon}
                    disabled={busy}
                    className={
                      a.destructive
                        ? 'text-muted-foreground hover:text-red-500'
                        : 'text-muted-foreground hover:text-foreground'
                    }
                    onClick={() => handleAction(f, a)}
                    tooltip={
                      <>
                        <span className="font-medium">{a.label}</span>
                        <span className="block text-muted-foreground">{a.tooltip}</span>
                      </>
                    }
                  />
                ))}
                {mode === 'advanced' && !revision && (
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <CopyButton
                        value={rawPath(f.path)}
                        aria-label={t`Copy path`}
                        className={cn(
                          buttonVariants({ variant: 'ghost', size: 'icon' }),
                          'h-5 w-5 text-muted-foreground hover:text-foreground',
                        )}
                      />
                    </TooltipTrigger>
                    <TooltipContent side="bottom" className="text-xs">
                      {t`Copy path: ${f.path}`}
                    </TooltipContent>
                  </Tooltip>
                )}
              </div>
            </>
          )}
        </div>
        {err && <p className="px-2 pb-1 text-[10px] text-red-500">{err}</p>}
      </div>
    );
  };

  // One pass over the files, split by BUCKETS' own classifier — the chips and
  // the sections below both read these, so a count can never disagree with its
  // list.
  const buckets = BUCKETS.map((b) => ({
    ...b,
    label: i18n._(b.label),
    files: (data?.files.filter((f) => bucketOf(f.status) === b.key) ?? []).sort((x, y) =>
      sort ? ((x[sort.by] ?? 0) - (y[sort.by] ?? 0)) * (sort.dir === 'asc' ? 1 : -1) : 0,
    ),
  }));
  const SortArrow = ({ by }: { by: 'insertions' | 'deletions' }) =>
    sort?.by === by ? sort.dir === 'desc' ? <ArrowDown className="h-3 w-3" /> : <ArrowUp className="h-3 w-3" /> : null;

  // Line totals across every file, so the chips answer "how big is this
  // change" and not just "how many files". Binary files carry null counts and
  // contribute nothing.
  const sloc = (data?.files ?? []).reduce(
    (acc, f) => ({ added: acc.added + (f.insertions ?? 0), removed: acc.removed + (f.deletions ?? 0) }),
    { added: 0, removed: 0 },
  );
  const net = sloc.added - sloc.removed;

  return (
    <ReviewLaunchedContext.Provider value={onReviewLaunched}>
      <TooltipProvider delayDuration={400}>
        <div className="flex flex-1 flex-col overflow-hidden">
          {revision && (
            <div className="flex items-center gap-2 border-b px-3 py-2">
              <Button variant="ghost" size="sm" onClick={() => openReview()} className="h-6 gap-1 px-1.5 text-xs">
                <ArrowLeft className="h-3.5 w-3.5" />
                <Trans>Working tree</Trans>
              </Button>
              <span className="text-xs font-medium">
                <Trans>Commit</Trans> <span className="font-mono">{revision.slice(0, 7)}</span>
              </span>
              <div className="ms-auto">
                <ReviewInWorker workdir={workdir} commit={revision} testIdPrefix="git-review-commit" />
              </div>
            </div>
          )}
          {/* Header */}
          {!revision && (
            <div className="flex items-center justify-between border-b px-3 py-2">
              <div className="flex min-w-0 flex-1 flex-col">
                <div className="flex min-w-0 items-center gap-1.5">
                  <GitBranch className="h-3.5 w-3.5 shrink-0 text-muted-foreground" />
                  <span className="truncate text-sm font-medium">
                    {data?.error ? <Trans>Not a git repo</Trans> : (data?.branch ?? 'git')}
                  </span>
                  {data && !data.error && data.branch && (
                    <CopyButton
                      value={data.branch}
                      title={t`Copy branch name`}
                      testId="git-panel-copy-branch"
                      className="shrink-0 text-muted-foreground hover:text-foreground"
                    />
                  )}
                  {data && !data.error && data.branch && !data.upstream && (
                    <>
                      <HeaderChip
                        title={data.upstreamCandidate ? t`Track ${data.upstreamCandidate}` : t`No upstream configured`}
                        testId="git-panel-no-upstream"
                      >
                        <Trans>No upstream configured</Trans>
                      </HeaderChip>
                      {data.upstreamCandidate && (
                        <Button
                          variant="link"
                          size="sm"
                          className="h-5 px-1 text-xs"
                          data-testid="git-panel-set-upstream"
                          disabled={settingUpstream}
                          onClick={async () => {
                            setSettingUpstream(true);
                            setUpstreamError(null);
                            try {
                              const result = await git.setUpstream(data.branch!);
                              if (result.error) setUpstreamError(result.error);
                              else {
                                await fetchStatus();
                                onPushed?.();
                              }
                            } catch (error) {
                              setUpstreamError(String(error));
                            } finally {
                              setSettingUpstream(false);
                            }
                          }}
                        >
                          <Trans>Set it</Trans>
                        </Button>
                      )}
                    </>
                  )}
                  {upstreamError && (
                    <span role="alert" className="text-xs text-destructive">
                      {upstreamError}
                    </span>
                  )}
                  {data && !data.error && data.upstream && data.ahead === 0 && data.behind === 0 && (
                    <HeaderChip title={t`Same commits as ${data.upstream}`} testId="git-panel-in-sync">
                      <Trans>Up to date</Trans>
                    </HeaderChip>
                  )}
                  {data && !data.error && data.ahead > 0 && (
                    <UnpushedCommitsBadge
                      git={git}
                      workdir={workdir}
                      ahead={data.ahead}
                      onSelect={(commit) => openReview(commit.hash)}
                    />
                  )}
                  {data && !data.error && data.behind > 0 && (
                    <HeaderChip className="bg-amber-500/20 text-amber-500">↓{data.behind}</HeaderChip>
                  )}
                </div>
                {data && !data.error && data.remoteUrl && (
                  <div className="flex min-w-0 items-center gap-1 pl-5 text-[10px] text-muted-foreground">
                    {data.remoteWebUrl ? (
                      <button
                        type="button"
                        onClick={() => openExternal(data.remoteWebUrl!)}
                        title={t`Open in browser`}
                        data-testid="git-panel-open-remote"
                        className="truncate hover:text-foreground hover:underline"
                      >
                        {data.remoteUrl}
                      </button>
                    ) : (
                      <span className="truncate" data-testid="git-panel-remote">
                        {data.remoteUrl}
                      </span>
                    )}
                    <CopyButton
                      value={data.remoteUrl}
                      title={t`Copy remote URL`}
                      testId="git-panel-copy-remote"
                      className="shrink-0 hover:text-foreground"
                      iconClassName="h-2.5 w-2.5"
                    />
                  </div>
                )}
              </div>
              <div className="flex items-center gap-1">
                {!data?.error && (data?.files?.length ?? 0) > 0 && (
                  <ReviewInWorker workdir={workdir} testIdPrefix="git-review-changes" />
                )}
                {!data?.error && (
                  <Tooltip>
                    <TooltipTrigger asChild>
                      <Button
                        variant="ghost"
                        size="sm"
                        onClick={() => setMode((m) => (m === 'standard' ? 'advanced' : 'standard'))}
                        className="h-6 px-1.5 text-[10px] capitalize"
                        data-testid="git-panel-mode"
                      >
                        {mode}
                      </Button>
                    </TooltipTrigger>
                    <TooltipContent side="bottom" className="text-xs">
                      <span className="font-medium">
                        {mode === 'standard' ? <Trans>Standard mode</Trans> : <Trans>Advanced mode</Trans>}
                      </span>
                      <span className="block text-muted-foreground">
                        {mode === 'standard' ? (
                          <Trans>Simple actions — click to show all git operations</Trans>
                        ) : (
                          <Trans>All git operations — click for simplified actions</Trans>
                        )}
                      </span>
                    </TooltipContent>
                  </Tooltip>
                )}
                {!data?.error && !revision && (data?.files?.length ?? 0) > 0 && (
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => setConfirmingDiscardAll(true)}
                    disabled={busyPath === ALL_FILES}
                    className="h-6 gap-1 px-1.5 text-[10px]"
                    title={t`Discard all changes: back to the last commit`}
                    data-testid="git-panel-discard-all"
                  >
                    <Undo2 className="h-3.5 w-3.5" />
                    <Trans>Discard all</Trans>
                  </Button>
                )}
                {!data?.error && (
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={() => void push()}
                    disabled={pushing}
                    className="h-6 gap-1 px-1.5 text-[10px]"
                    title="git push"
                    data-testid="git-panel-push"
                  >
                    <GitPushIcon busy={pushing} />
                    <Trans>Push all changes</Trans>
                  </Button>
                )}
                <Button
                  variant="ghost"
                  size="sm"
                  onClick={() => {
                    setLoading(true);
                    void fetchStatus();
                  }}
                  className="h-6 w-6 p-0"
                >
                  <RefreshCw className="h-3.5 w-3.5" />
                </Button>
              </div>
            </div>
          )}

          {/* Summary chips — new / changed / removed, at a glance */}
          {data && !data.error && (
            <div className="flex shrink-0 items-center gap-2 border-b px-3 py-2">
              {buckets.map((b) => (
                <div
                  key={b.key}
                  className={`flex items-center gap-2 rounded-lg border px-3 py-1.5 ${
                    b.files.length > 0 ? b.tone : 'border-border bg-muted/40 text-muted-foreground'
                  }`}
                >
                  <b.icon className="h-4 w-4 shrink-0" />
                  <span className="text-lg font-semibold tabular-nums leading-none">{b.files.length}</span>
                  <span className="text-[10px] font-medium uppercase tracking-wide opacity-80">{b.label}</span>
                </div>
              ))}
            </div>
          )}

          {/* Line totals — the size of the change, not just its file count */}
          {data && !data.error && data.files.length > 0 && (
            <div
              className="flex shrink-0 items-center gap-3 border-b px-3 py-1.5 text-[11px] tabular-nums"
              data-testid="git-panel-sloc"
            >
              <span className="text-[10px] font-medium uppercase tracking-wide text-muted-foreground">
                <Trans>Lines</Trans>
              </span>
              <button
                type="button"
                className="flex items-center gap-0.5 font-semibold text-green-500 hover:underline"
                onClick={() => toggleSort('insertions')}
                title={t`Sort by added lines`}
                data-testid="git-panel-sloc-added"
              >
                +{sloc.added}
                <SortArrow by="insertions" />
              </button>
              <button
                type="button"
                className="flex items-center gap-0.5 font-semibold text-red-500 hover:underline"
                onClick={() => toggleSort('deletions')}
                title={t`Sort by removed lines`}
                data-testid="git-panel-sloc-removed"
              >
                -{sloc.removed}
                <SortArrow by="deletions" />
              </button>
              <span
                className={`font-semibold ${net > 0 ? 'text-green-500' : net < 0 ? 'text-red-500' : 'text-muted-foreground'}`}
                data-testid="git-panel-sloc-net"
              >
                {net > 0 ? '+' : ''}
                {net}{' '}
                <span className="font-normal text-muted-foreground">
                  <Trans>net</Trans>
                </span>
              </span>
              {!revision && (
                <Button
                  variant="outline"
                  size="sm"
                  className="ml-auto h-6 gap-1 px-2 text-[11px]"
                  onClick={() => void runOp(ALL_FILES, () => git.commitAll())}
                  disabled={busyPath === ALL_FILES}
                  title={t`Commit all changes (no push)`}
                  data-testid="git-panel-commit-all"
                >
                  <GitCommitHorizontal className="h-3.5 w-3.5" />
                  <Trans>Commit all</Trans>
                </Button>
              )}
              {rowError?.path === ALL_FILES && (
                <span role="alert" className="text-destructive">
                  {rowError.message}
                </span>
              )}
            </div>
          )}

          {/* Body */}
          <div className="flex-1 overflow-y-auto p-1">
            {fetchError ? (
              <p role="alert" className="p-3 text-xs text-destructive">
                {fetchError}
              </p>
            ) : loading && !data ? (
              <div className="flex flex-col gap-1.5 p-2">
                {[1, 2, 3].map((i) => (
                  <div key={i} className="h-7 animate-pulse rounded bg-muted" />
                ))}
              </div>
            ) : data?.error ? (
              <div className="flex flex-col items-center gap-3 px-3 py-6">
                <p className="text-center text-xs text-muted-foreground">
                  <Trans>Not a git repository</Trans>
                </p>
                <Button
                  variant="outline"
                  size="sm"
                  className="h-7 gap-1.5 text-xs"
                  disabled={initing}
                  onClick={() => {
                    void handleGitInit();
                  }}
                >
                  <GitBranch className="h-3.5 w-3.5" />
                  {initing ? <Trans>Initializing…</Trans> : <Trans>Initialize git repo</Trans>}
                </Button>
                {initError && <p className="text-center text-[10px] text-red-500">{initError}</p>}
              </div>
            ) : !data || !data.files || data.files.length === 0 ? (
              <p className="mt-4 px-2 text-center text-xs text-muted-foreground">
                <Trans>No changes</Trans>
              </p>
            ) : (
              <div className="flex flex-col gap-2">
                {buckets
                  .filter((b) => b.files.length > 0)
                  .map((b) => (
                    <div key={b.key}>
                      <p className="px-2 py-1 text-[10px] font-semibold uppercase tracking-wide text-muted-foreground">
                        {b.label} ({b.files.length})
                      </p>
                      <div className="flex flex-col gap-0.5">{b.files.map((f, i) => renderFileRow(f, i))}</div>
                    </div>
                  ))}
              </div>
            )}
          </div>

          {/* Diff modal — rendered via portal so it's always on top */}
          {selectedFile && (
            <GitFileDiffModal
              computeNodeId={computeNodeId}
              workdir={workdir}
              filepath={selectedFile.path}
              status={selectedFile.status}
              revision={revision}
              open={!!selectedFile}
              onClose={() => openReview(revision)}
            />
          )}
          <ConfirmDialog
            open={confirmingDiscardAll}
            onOpenChange={setConfirmingDiscardAll}
            title={t`Discard all changes?`}
            description={t`Every pending change in this folder is dropped (files: ${data?.files?.length ?? 0}). Changed and removed files go back to the last commit, and new files are deleted from disk. This cannot be undone.`}
            confirmLabel={t`Discard all changes`}
            cancelLabel={t`Cancel`}
            variant="destructive"
            onConfirm={() => void runOp(ALL_FILES, () => git.discardAll())}
            testId="git-panel-discard-all-dialog"
          />
        </div>
      </TooltipProvider>
    </ReviewLaunchedContext.Provider>
  );
};
