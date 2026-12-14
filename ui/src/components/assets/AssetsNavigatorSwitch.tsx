import { lazy, Suspense } from 'react';
import { AssetEditor } from '@src/navigation/asset-doc-types';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { AssetsNavigator } from './AssetsNavigator';

// Lazy-loaded so non-agent asset routes don't pull in the agent-resources tree
// (cron, runs-on, helpdesk, inbound, first-agent modules).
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
  if (currentDock?.assetEditor === AssetEditor.AGENT) {
    return (
      <Suspense fallback={null}>
        <AgentResourcesNavigator />
      </Suspense>
    );
  }
  return <AssetsNavigator />;
}
