import { Trans } from '@lingui/react/macro';
import { CredentialsSubview, EMPTY_CREDENTIALS_STATUS } from '@sdk';
import { useAuth } from '@sdk/react/hooks';
import { ConnectionsManager } from '@src/components/connections-manager';
import { credentialDeploymentId, useCredentialsStatus } from '@src/components/credentials/use-credentials';
import { Tabs, TabsList, TabsTrigger } from '@src/components/ui/tabs';
import { useProjects } from '@src/hooks/use-projects';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { isHubOnly } from '@src/navigation/hub-runtime';
import { KeyRound } from 'lucide-react';
import React, { useMemo } from 'react';

import { credentialsTabs, parseCredentialsPointer } from './credentials-pointer';
import { EnvironmentTab } from './EnvironmentTab';
import { LoginRequiredPanel } from './LoginRequiredPanel';
import { RefusedFiles } from './RefusedFiles';

/**
 * Credentials — the one surface for everything a project or a person authenticates with, in two
 * tabs: Connections (sign-ins and credentials, as rows of one table) and Environment (the env files
 * a project reads, and their variables).
 *
 * The project lives in the pointer, never in local state — a reload lands where
 * you were. There is no picker here: the project is the one already selected in
 * the app, which `navigation.openCredentials` — every way in — puts in the URL.
 */
export const CredentialsView: React.FC = () => {
  const { user } = useAuth();
  const { currentDock, navigation } = useDockNavigation();
  const { projects } = useProjects();

  // The tab, like the project, is the pointer's. A retired subview (`api-keys`) lands on the
  // leading tab rather than 404-ing, so old saved tabs and bookmarks still resolve.
  const tabs = credentialsTabs(isHubOnly());
  const parsed = parseCredentialsPointer(currentDock?.pointer, tabs[0]);
  const { projectId, entry } = parsed;
  const tab = tabs.includes(parsed.tab) ? parsed.tab : tabs[0];

  // An unscoped URL manages the person's credentials. Falling back to a
  // recent/context project silently turns Test into a project permission check
  // and grants new connections to a project the URL does not name.
  const selected = useMemo(
    () => (projects ?? []).find((p) => p.id === projectId),
    [projects, projectId],
  );

  // The table's own status entry, so this is the cached status, not a second fetch.
  const { data: status = EMPTY_CREDENTIALS_STATUS } = useCredentialsStatus(
    selected?.id ?? null,
    credentialDeploymentId(currentDock),
  );

  if (!user?.id) {
    // One guard for the whole view rather than three near-identical ones.
    return <LoginRequiredPanel message={<Trans>Please log in to view and manage credentials.</Trans>} />;
  }

  return (
    <div className="flex h-full flex-col" data-testid="credentials-view">
      {/* Fixed height: the tabs are taller than the title, so an auto-height
          header would jump when they render. */}
      <div className="flex h-11 shrink-0 items-center gap-3 border-b px-4">
        <KeyRound className="h-4 w-4" />
        <h2 className="text-sm font-semibold">
          <Trans>Credentials</Trans>
        </h2>

        {tabs.length > 1 && (
          <Tabs value={tab} onValueChange={(next) => navigation.openCredentials(next as CredentialsSubview, projectId)}>
            <TabsList className="h-8">
              <TabsTrigger value={CredentialsSubview.CONNECTIONS} className="h-6 text-xs" data-testid="credentials-tab-connections">
                <Trans>Connections</Trans>
              </TabsTrigger>
              <TabsTrigger value={CredentialsSubview.ENVIRONMENT} className="h-6 text-xs" data-testid="credentials-tab-environment">
                <Trans>Environment</Trans>
              </TabsTrigger>
            </TabsList>
          </Tabs>
        )}
      </div>

      <div className="min-h-0 flex-1 overflow-auto p-4">
        {tab === CredentialsSubview.ENVIRONMENT ? (
          <EnvironmentTab project={selected} />
        ) : (
          <>
            <RefusedFiles refused={status.refused ?? []} projectId={selected?.id ?? null} />
            <ConnectionsManager projectTypeId={selected?.typeId} project={selected} header={false} selectedTypeid={entry} />
          </>
        )}
      </div>
    </div>
  );
};
