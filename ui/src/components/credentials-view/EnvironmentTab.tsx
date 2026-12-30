import { useLingui } from '@lingui/react/macro';
import { credentialsService, EMPTY_CREDENTIALS_STATUS, type Project } from '@sdk';
import { DetectedKeys, type DetectedKeyDetails } from '@src/components/credentials/DetectedKeys';
import {
  credentialDeploymentId,
  useCredentialsStatus,
  useRefreshCredentials,
} from '@src/components/credentials/use-credentials';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import React, { useMemo } from 'react';

import { buildDetectedGroups, envFileOwner, type DetectedGroup, type EnvFileEntry } from './credential-rows';
import { EnvFilesLine } from './EnvFilesChip';

/** The URL option naming the one env file whose variables are shown; absent shows every file. */
export const ENV_FILE_OPTION = 'file';

/**
 * Credentials › Environment: the env files a project reads, and every variable in them as one table.
 * The file shown lives in the URL, like the project.
 */
export const EnvironmentTab: React.FC<{ project: Project | undefined }> = ({ project }) => {
  const { t } = useLingui();
  const { currentDock, navigation } = useDockNavigation();
  const deployment = credentialDeploymentId(currentDock);
  const { data: status = EMPTY_CREDENTIALS_STATUS } = useCredentialsStatus(project?.id ?? null, deployment);
  const refresh = useRefreshCredentials();
  const groups = useMemo(() => buildDetectedGroups(status, true), [status]);
  const owner = (file: Pick<EnvFileEntry, 'scope' | 'extraPath'>) =>
    envFileOwner(file, project?.name ?? t`Project`, t`Me`);

  const save = async (group: DetectedGroup, { key, value, spec }: DetectedKeyDetails) => {
    await credentialsService.save({
      scope: group.scope,
      project_id: group.projectId,
      deployment_id: deployment ?? undefined,
      auto_declare: true,
      manifest: { name: '', vars: { [key]: spec ?? {} } },
      values: value ? { [key]: value } : {},
    });
    await refresh();
  };

  return (
    <div data-testid="credentials-environment">
      <EnvFilesLine status={status} project={project} owner={owner} />
      <div className="max-w-5xl">
        <DetectedKeys
          groups={groups}
          file={currentDock?.options?.[ENV_FILE_OPTION] || null}
          onFile={(path) => currentDock && navigation.openDock(currentDock.withOption(ENV_FILE_OPTION, path))}
          owner={owner}
          onSave={save}
        />
      </div>
    </div>
  );
};
