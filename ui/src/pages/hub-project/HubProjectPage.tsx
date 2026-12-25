import { APIEntity, dataContext, dataManager, Project, QueryRequest, TypeId } from '@sdk';
import { useQueries } from '@tanstack/react-query';
import { AssetEditorRouter } from '@src/components/assets/editor/AssetEditorRouter';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { hubProjectAssetDock, isProjectGitSub } from '@src/lib/hub-page-url';
import { HubProjectGitView } from './HubProjectGitView';
import { ProjectHome } from '@src/components/project-home/ProjectHome';
import { ProjectPlugins } from '@src/components/project-plugins/ProjectPlugins';
import { useProjectPlugins } from '@src/components/project-plugins/use-plugin';
import { AssetMode } from '@src/navigation/asset-doc-types';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { Trans } from '@lingui/react/macro';
import { useMemo } from 'react';

import { hubEditableAssetTypes } from './hub-editable-asset-types';

type HubAssetRow = APIEntity<never> & { id: string; type: string; displayName: string; typeId: TypeId };

function HubProjectAssets({ projectId }: { projectId: string }) {
  const { navigation } = useDockNavigation();
  const projectTypeId = useMemo(() => new TypeId(Project.type, projectId), [projectId]);
  const assetTypes = useMemo(
    () => hubEditableAssetTypes(dataManager.getAllTypeInfos(), dataContext.bootstrapInfo?.schemas ?? []),
    [],
  );
  const queries = useQueries({
    queries: assetTypes.map((type) => ({
      queryKey: ['hub-project-assets', projectId, type],
      queryFn: () =>
        dataManager.query<HubAssetRow>(
          new QueryRequest({ type, scope: [projectTypeId], name: `hub-project-assets:${projectId}:${type}` }),
        ),
    })),
  });
  const assets = queries
    .flatMap((query) => query.data ?? [])
    .sort((a, b) => a.displayName.localeCompare(b.displayName));
  const { data: plugins } = useProjectPlugins(projectId);
  const isLoading = queries.some((query) => query.isLoading);

  if (isLoading)
    return (
      <p className="text-sm text-muted-foreground">
        <Trans>Loading…</Trans>
      </p>
    );
  if (!assetTypes.length || !assets.length) {
    return plugins?.length ? null : (
      <p className="text-sm text-muted-foreground">
        <Trans>No published assets yet.</Trans>
      </p>
    );
  }

  return (
    <div className="flex flex-col gap-3" data-testid="hub-project-assets">
      <h2 className="text-sm font-medium text-muted-foreground">
        <Trans>Assets</Trans>
      </h2>
      <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
        {assets.map((asset) => {
          const AssetIcon = iconForType(asset.type);
          return (
            <button
              key={asset.typeId.toString()}
              type="button"
              onClick={() => navigation.openDock(hubProjectAssetDock(projectId, asset.typeId))}
              className="flex items-center gap-3 rounded-lg border border-border bg-card px-4 py-3 text-start transition-colors hover:bg-accent"
              data-testid={`hub-project-asset-${asset.typeId.toString()}`}
            >
              <AssetIcon className="h-4 w-4 shrink-0 text-muted-foreground" />
              <span className="min-w-0 flex-1 truncate text-sm">{asset.displayName}</span>
            </button>
          );
        })}
      </div>
    </div>
  );
}


export function HubProjectPage() {
  const { currentDock } = useDockNavigation();
  const { projectId, assetSubPointer } = DockPointer.splitProjectPointer(currentDock?.pointer);

  if (!projectId) {
    return (
      <div className="flex h-full items-center justify-center text-sm text-muted-foreground">
        <Trans>Project not found.</Trans>
      </div>
    );
  }
  if (isProjectGitSub(assetSubPointer)) {
    return <ProjectHome spawnProjectId={projectId} cloudContent={<HubProjectGitView projectId={projectId} />} />;
  }
  // The project's own pages (Setup, Deployments, Plugins) are pages of Project Home, as on the desk's AssetsPage —
  // not asset editors: handed to the editor router they rendered "Invalid asset pointer".
  const setupPage = assetSubPointer === (AssetMode.PROJECT_SETUP as string);
  const deploymentsPage = assetSubPointer === (AssetMode.PROJECT_DEPLOYMENTS as string);
  const pluginsPage = assetSubPointer === (AssetMode.PROJECT_PLUGINS as string);
  // Approved exception to "one view on the hub and the desktop" (2026-12-07): the People tab is the desktop's,
  // because stakeholders stay on a person's machine and the hub holds none. Its URL shows the project page here.
  const ownPage = setupPage || deploymentsPage || pluginsPage;
  if (assetSubPointer && !ownPage && assetSubPointer !== (AssetMode.PROJECT_PEOPLE as string)) {
    return <AssetEditorRouter pointer={assetSubPointer} hubReflect />;
  }
  return (
    <ProjectHome
      spawnProjectId={projectId}
      setupPage={setupPage}
      deploymentsPage={deploymentsPage}
      pluginsPage={pluginsPage}
      cloudContent={
        <div className="flex flex-col gap-6">
          <HubProjectAssets projectId={projectId} />
          <ProjectPlugins projectId={projectId} />
        </div>
      }
    />
  );
}

export default HubProjectPage;
