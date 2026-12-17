import { lazy, Suspense } from 'react';
import { AssetEditor } from '@src/navigation/asset-doc-types';
import { useDockNavigation } from '@src/navigation/useDockNavigation';

// Symmetrically lazy-loaded so agent editor routes don't pull in the full
// file-tree / quick-create / RAG navigator, and non-agent routes don't pull in
// the agent-resources tree.
const AssetsNavigator = lazy(() =>
  import('./AssetsNavigator').then((m) => ({
    default: m.AssetsNavigator,
  })),
);

const AgentResourcesNavigator = lazy(() =>
  import('@src/components/agent-resources/AgentResourcesNavigator').then((m) => ({
    default: m.AgentResourcesNavigator,
  })),
);

/**
 * Zone B for asset views: the tree, except while an agent is being edited. A
 * switch component, not a branch inside `AssetsNavigator` — its top-level
 * `useAssetsModel()` would become conditional. Pure URL read, no lookup.
 */
export function AssetsNavigatorSwitch() {
  const { currentDock } = useDockNavigation();
  const isAgentEditor = currentDock?.assetEditor === AssetEditor.AGENT;
  return (
    <Suspense fallback={null}>
      {isAgentEditor ? <AgentResourcesNavigator /> : <AssetsNavigator />}
    </Suspense>
  );
}
