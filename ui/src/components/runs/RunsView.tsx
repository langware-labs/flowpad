/**
 * Runs — one place that answers "what ran, and what came out".
 *
 * Before this there were eight surfaces showing a run and not one was a
 * destination: every list was keyed on the entity that SPAWNED the run, so a
 * run with no spawning entity — an ingest driver's worker, an agent launched
 * from its profile — could not be reached from the UI at all.
 *
 * Master–detail, and the detail leads with the OUTPUT. The old panel led with
 * the journal, which is backwards: the artifact is what you came for, and the
 * timeline is forensics for when it went wrong.
 *
 * URL-first: the selected run and the scope both live in the dock's options
 * (`?run=…&flow_id=…`), never in local state, so every row is linkable and a
 * reload lands where you were. The scope keys go to the backend untranslated —
 * see PROCESS_RUN_SCOPE_KEYS.
 */
import { Trans } from '@lingui/react/macro';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Deployment } from '@sdk';
import apiClient from '@sdk/client';
import { useOnTag } from '@sdk/react/hooks';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { DockPointer, PROCESS_RUN_SCOPE_KEYS, type ProcessRunScope } from '@src/navigation/DockPointer';
import { RunDetail } from './RunDetail';
import { RunRow, type RunSummary } from './RunRow';
import { RunFilters, matchesFilters, type RunFilterState, NO_RUN_FILTERS } from './RunFilters';
import './runs.css';

const PAGE = 50;

interface RunsResponse {
  runs: RunSummary[];
  limit: number;
  offset: number;
  scope: ProcessRunScope;
}

/** `?flow_id=…&agent=…` → the query string the backend expects, or ''. */
export function scopeQuery(scope: ProcessRunScope): string {
  const params = new URLSearchParams();
  for (const key of PROCESS_RUN_SCOPE_KEYS) {
    const value = scope[key];
    if (value) params.set(key, value);
  }
  const query = params.toString();
  return query ? `&${query}` : '';
}

/** The cloud deployment a scope names, or null: its runs are on its own machine, not in this computer's list. */
async function cloudDeployment(scope: ProcessRunScope): Promise<Deployment | null> {
  if (!scope.deployment_id) return null;
  const held = await Deployment.getById<Deployment>(scope.deployment_id).catch(() => null);
  // A person's placement of a private deployment is held on the hub only.
  const deployment = held ?? (await Deployment.fromHub(scope.deployment_id).catch(() => null));
  return deployment && !deployment.isLocal ? deployment : null;
}

/**
 * The runs list. Rendered both as the `/dock/process-runs` destination (no
 * props — scope and selection come from the URL) and, with an explicit
 * `scope`, inside the graph-workflow studio and the run-preview dialog. One
 * component, three surfaces: the alternative was a fourth divergent renderer,
 * and there were already three.
 */
export function RunsView({
  scope: fixedScope,
  onSelect,
  selectedId,
  compact,
}: {
  /** When given, the list is pinned to this scope and the URL is not read. */
  scope?: ProcessRunScope;
  /** Embedded surfaces own their own selection; the destination uses the URL. */
  onSelect?: (runId: string | null) => void;
  selectedId?: string | null;
  compact?: boolean;
} = {}) {
  const { navigation, currentDock } = useDockNavigation();
  const embedded = !!fixedScope;

  const scope = useMemo(
    () => fixedScope ?? currentDock?.processRunScope ?? {},
    // The dock is a fresh object per URL change; its scope is value-stable.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [fixedScope, JSON.stringify(fixedScope ?? currentDock?.processRunScope ?? {})],
  );
  const selected = embedded ? (selectedId ?? null) : (currentDock?.selectedRunId ?? null);

  const [runs, setRuns] = useState<RunSummary[]>([]);
  const [loading, setLoading] = useState(true);
  /** The machine these runs are on; a cloud one is read through the hub. */
  const [cloud, setCloud] = useState(false);
  const [unreachable, setUnreachable] = useState(false);
  const [filters, setFilters] = useState<RunFilterState>(NO_RUN_FILTERS);

  // Only the newest read answers: a cloud machine takes seconds, and the scope may have changed meanwhile.
  const latest = useRef(0);
  const load = useCallback(async () => {
    const mine = ++latest.current;
    const remote = await cloudDeployment(scope);
    let listed: RunSummary[] | null = null;
    try {
      listed = remote
        ? await remote.runs<RunSummary>(PAGE)
        : ((await apiClient.get<RunsResponse | null>(`/runs?limit=${PAGE}${scopeQuery(scope)}`))?.runs ?? []);
    } catch {
      // An empty list is the honest fallback; the detail pane explains itself.
    }
    if (mine !== latest.current) return;
    setCloud(!!remote);
    setRuns(listed ?? []);
    setUnreachable(!!remote && !listed);
    setLoading(false);
  }, [scope]);

  useEffect(() => {
    // Another scope's rows are never shown under this one.
    setRuns([]);
    setLoading(true);
    void load();
    return () => {
      latest.current += 1;
    };
  }, [load]);

  // A run that starts or finishes should appear without a refresh. Both
  // families are already on the bus, so this needs no new plumbing. A cloud machine's are not on this bus.
  useOnTag('agent.status', () => void (cloud || load()));
  useOnTag('graph_workflow.done', () => void (cloud || load()));

  const select = useCallback(
    (runId: string | null) => {
      if (onSelect) {
        onSelect(runId);
        return;
      }
      navigation.openDock(DockPointer.forProcessRuns({ ...scope, run: runId }));
    },
    [navigation, onSelect, scope],
  );

  const shown = useMemo(() => runs.filter((r) => matchesFilters(r, filters)), [runs, filters]);

  return (
    <div className={`runs ${compact ? 'compact' : ''}`}>
      <aside className="runs-list">
        <RunFilters
          runs={runs}
          value={filters}
          onChange={setFilters}
          shown={shown.length}
          scope={scope}
          // Only the destination can widen its own scope — an embedded list is
          // pinned by the surface that hosts it.
          onClearScope={embedded ? undefined : () => navigation.openDock(DockPointer.forProcessRuns())}
        />
        {loading ? (
          <p className="runs-empty">
            <Trans>loading…</Trans>
          </p>
        ) : shown.length === 0 ? (
          <p className="runs-empty">
            {unreachable ? (
              <Trans>Could not reach this cloud machine. It may be paused.</Trans>
            ) : runs.length === 0 ? (
              <Trans>
                No runs yet. Anything that spawns a worker — a flow, an agent, a data source — shows up here.
              </Trans>
            ) : (
              <Trans>No run matches these filters.</Trans>
            )}
          </p>
        ) : (
          <ol className="runs-rows">
            {shown.map((run) => (
              <RunRow
                key={run.id}
                run={run}
                active={run.id === selected}
                onSelect={() => select(run.id === selected ? null : run.id)}
              />
            ))}
          </ol>
        )}
      </aside>
      <section className="runs-detail">
        {selected ? (
          <RunDetail
            runId={selected}
            onMachine={cloud || loading ? { run: runs.find((r) => r.id === selected) ?? null, loading } : undefined}
          />
        ) : (
          <p className="runs-empty pad">
            <Trans>Select a run to see what it produced.</Trans>
          </p>
        )}
      </section>
    </div>
  );
}

export default RunsView;
