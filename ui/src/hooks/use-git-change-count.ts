import { useCallback, useEffect, useRef, useState } from 'react';
import { fsManager, recheckMdSync, type GitConflict } from '@sdk';
import { useAfterPrimaryContent } from '@sdk/react/primary-content';
import { getGitFetch, getGitStatus } from '@src/lib/git-status-cache';

export interface UseGitChangeCountResult {
  /** Total changed + untracked files, or null when unknown / no workdir. */
  count: number | null;
  /** Local commits not yet pushed (e.g. an auto-committed asset save). */
  ahead: number;
  /** Upstream commits not yet pulled — as of the last background fetch. */
  behind: number;
  /** True when the workdir is a git repo (no status error). */
  hasRepo: boolean;
  /** Current branch name, or null. */
  branch: string | null;
  /** Set while the tree is stuck mid-conflict — the footer offers Resolve. */
  conflict: GitConflict | null;
  /** Re-fetch the status (e.g. after a push or closing the diff modal). */
  refresh: () => void;
}

/** UI-driven background poll interval for the footer git status. */
const POLL_MS = 10 * 60 * 1000; // 10 minutes

/**
 * Single source for the footer git status (pending-change count + branch) of a
 * project's working tree. Mirrors ``GitPanel.fetchStatus`` (the same
 * ``git-ops status`` action). Fetches on mount and whenever
 * ``computeNodeId``/``workdir`` change — i.e. on project switch — plus a
 * lightweight UI-driven poll every 10 minutes, plus whenever
 * any editor writes a file (``fsManager.onFileWritten`` — asset saves
 * are auto-committed). One ``fetchStatus`` powers all
 * triggers (switch / poll / write / explicit refresh) so there is no duplicate
 * status logic.
 *
 * ``behind`` needs the network, which ``status`` never touches: on mount,
 * project switch, poll and explicit refresh — not on every file write — a
 * background ``git fetch`` follows the status, and its answer moves
 * ``behind``. The pill never waits on it. Mount and switch reuse a fetch from
 * the last poll interval (``getGitFetch``); poll and refresh force a new one.
 */
export function useGitChangeCount(computeNodeId: string | null, workdir: string | null): UseGitChangeCountResult {
  const [count, setCount] = useState<number | null>(null);
  const [ahead, setAhead] = useState(0);
  const [behind, setBehind] = useState(0);
  const [hasRepo, setHasRepo] = useState(false);
  const [branch, setBranch] = useState<string | null>(null);
  const [conflict, setConflict] = useState<GitConflict | null>(null);
  // Only the latest request may write: after a project switch the previous
  // workdir's status can still land, and a slow repo lands last. Unmount bumps
  // it too, so nothing in flight writes into an unmounted hook.
  const latestRequestRef = useRef(0);
  // Same rule for the background fetch, on its own counter: a status landing
  // mid-fetch must not discard the fetch's fresher ``behind``.
  const latestFetchRef = useRef(0);

  const fetchStatus = useCallback(
    async (force = false) => {
      const request = ++latestRequestRef.current;
      if (!computeNodeId || !workdir) {
        setCount(null);
        setAhead(0);
        setBehind(0);
        setHasRepo(false);
        setBranch(null);
        setConflict(null);
        return;
      }
      // Shared cache dedups the cross-tab mount burst; force on poll/refresh.
      const result = await getGitStatus(computeNodeId, workdir, { force });
      // Markdown sync follows the project's git status: whatever made git worth re-reading may have moved it too.
      void recheckMdSync();
      if (request !== latestRequestRef.current) return;
      if (!result || result.error) {
        setHasRepo(false);
        setCount(null);
        setAhead(0);
        setBehind(0);
        setBranch(null);
        setConflict(null);
      } else {
        setHasRepo(true);
        setCount(result.files?.length ?? 0);
        setAhead(result.ahead ?? 0);
        setBehind(result.behind ?? 0);
        setBranch(result.branch ?? null);
        setConflict(result.conflict ?? null);
      }
    },
    [computeNodeId, workdir],
  );

  const fetchRemote = useCallback(
    async (force: boolean) => {
      const request = ++latestFetchRef.current;
      if (!computeNodeId || !workdir) return;
      // Shared and reused across mounts: a project switch does not hit the network again.
      const result = await getGitFetch(computeNodeId, workdir, { force });
      if (request !== latestFetchRef.current || !result || result.error) return;
      setBehind(result.behind ?? 0);
    },
    [computeNodeId, workdir],
  );

  const checkAll = useCallback(
    async (force: boolean) => {
      await fetchStatus(force);
      void fetchRemote(force);
    },
    [fetchStatus, fetchRemote],
  );

  const started = useAfterPrimaryContent();

  useEffect(() => {
    if (!started) return;
    void checkAll(false);
    const interval = setInterval(() => {
      void checkAll(true);
    }, POLL_MS);
    // Every editor saves through fsManager, and a save to a git-tracked asset
    // is auto-committed server-side — so any write may have changed git state.
    const unsubscribeWrites = fsManager.onFileWritten(() => {
      void fetchStatus(true);
    });
    // A resolver agent (or the user's own terminal) changes git state without
    // writing through the editor; coming back to the window is when to look,
    // or a resolved conflict keeps showing until the 10-minute poll. Unforced:
    // the shared cache absorbs focus bursts.
    const onFocus = () => void fetchStatus(false);
    window.addEventListener('focus', onFocus);
    return () => {
      window.removeEventListener('focus', onFocus);
      latestRequestRef.current++;
      latestFetchRef.current++;
      clearInterval(interval);
      unsubscribeWrites();
    };
  }, [fetchStatus, checkAll, started]);

  const refresh = useCallback(() => {
    void checkAll(true);
  }, [checkAll]);

  return { count, ahead, behind, hasRepo, branch, conflict, refresh };
}
