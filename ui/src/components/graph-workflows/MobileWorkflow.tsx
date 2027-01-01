import { useLingui } from '@lingui/react/macro';
import { ChevronRight } from 'lucide-react';
import type { GraphWorkflow } from '@sdk';
import { useEntitiesQuery } from '@sdk/react/hooks';
import { DockPointer, useDockNavigation } from '@src/navigation';
import { NODE_PARAM, PANEL_PARAM } from '@src/navigation/DockPointer';
import { flowsQuery } from './GraphWorkflowsNavigator';
import { asStr, nodeStatusLine } from './fmt';
import { RunsPanel } from './panels/RunsPanel';
import { useStudio, type GraphWorkflowDoc } from './store';

export function MobileWorkflowList() {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const { data: flows = [], isLoading } = useEntitiesQuery<GraphWorkflow>(flowsQuery);
  return (
    <section className="h-full overflow-y-auto px-4">
      {flows.map((flow) => (
        <button
          className="mobile-row w-full text-start"
          key={flow.id}
          onClick={() => navigation.openDock(DockPointer.forGraphWorkflow(flow.id))}
        >
          <span className="min-w-0 flex-1 truncate font-medium">{flow.name || t`Untitled workflow`}</span>
          <ChevronRight size={18} className="rtl:-scale-x-100" />
        </button>
      ))}
      {!flows.length && (
        <p className="mobile-subtitle py-4">{isLoading ? t`Loading workflows…` : t`No workflows yet.`}</p>
      )}
    </section>
  );
}

/** Preserve branches and cycles by listing each step's real connections. */
export function MobileWorkflow({ doc, name, id }: { doc: GraphWorkflowDoc; name: string; id: string }) {
  const { t } = useLingui();
  const { currentDock, navigation } = useDockNavigation();
  const statuses = useStudio((s) => s.nodeStatus);
  const openRuns = (run?: string | null) =>
    navigation.openDock(DockPointer.forGraphWorkflow(id, { panel: 'runs', run }));
  if (currentDock?.options?.[PANEL_PARAM] === 'runs') {
    return (
      <section className="graph-workflows">
        <div className="h-full overflow-y-auto p-4">
          <h2 className="break-words text-xl font-semibold">{name}</h2>
          <RunsPanel onSelectRun={openRuns} />
        </div>
      </section>
    );
  }

  const steps = new Map(doc.nodes.map((node) => [node.id, node]));
  const next = new Map<string, string[]>();
  for (const { from, to } of doc.edges) {
    if (!next.has(from.node)) next.set(from.node, []);
    next.get(from.node)!.push(steps.get(to.node)?.name || to.node);
  }

  const selected = steps.get(currentDock?.options?.[NODE_PARAM] ?? '');
  const live = selected && statuses[selected.id];
  const data = selected?.node_data;
  const input = [data?.program_ref, data?.prompt, data?.function, data?.typeid].map(asStr).filter(Boolean).join('\n');
  const output = [live?.lastStdout, live?.lastStderr, live?.error].filter(Boolean).join('\n');
  return (
    <section className="h-full overflow-y-auto p-4">
      <h2 className="break-words text-xl font-semibold">{selected?.name || name}</h2>
      {selected ? (
        <div className="my-4 space-y-3">
          <p className="mobile-subtitle">
            {selected.node_type} · {nodeStatusLine(live, undefined, Date.now()).text}
          </p>
          {input && (
            <>
              <h3 className="font-medium">{t`Input`}</h3>
              <p className="whitespace-pre-wrap break-words">{input}</p>
            </>
          )}
          {output && (
            <>
              <h3 className="font-medium">{t`Output`}</h3>
              <pre className="overflow-auto rounded-lg bg-muted p-3 text-xs">{output}</pre>
            </>
          )}
        </div>
      ) : (
        doc.nodes.map((node) => (
          <button
            key={node.id}
            className="mobile-row w-full text-start"
            onClick={() => navigation.openDock(DockPointer.forGraphWorkflow(id, { node: node.id }))}
          >
            <span className="min-w-0 flex-1">
              <span className="block truncate font-semibold">{node.name || node.id}</span>
              <span className="mobile-subtitle block break-words">
                {node.node_type} · {nodeStatusLine(statuses[node.id], undefined, Date.now()).text}
              </span>
              {next.has(node.id) && (
                <span className="mobile-subtitle block break-words">→ {next.get(node.id)?.join(', ')}</span>
              )}
            </span>
            <ChevronRight size={18} className="rtl:-scale-x-100" />
          </button>
        ))
      )}
      {!doc.nodes.length && <p className="mobile-subtitle py-4">{t`No steps yet.`}</p>}
      <button
        className="mt-4 min-h-11 w-full rounded-xl bg-muted font-medium"
        onClick={() => openRuns()}
      >{t`Run details`}</button>
    </section>
  );
}
