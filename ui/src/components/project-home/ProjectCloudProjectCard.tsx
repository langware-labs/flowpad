import type { Project } from '@sdk';
import React from 'react';
import { Trans } from '@lingui/react/macro';
import { CloudAccountRow } from '@src/components/credentials/CloudAccountRow';
import { useCloudDrivers } from '@src/components/credentials/use-secret-manager';

/**
 * The project's cloud project: a provider and its project id (`project_manifest.json` `cloud`), picked in the row's
 * ⋯. Google Secret Manager takes its project from it, so adding that vault asks nothing.
 */
export const ProjectCloudProjectCard: React.FC<{ project: Project }> = ({ project }) => {
  const drivers = useCloudDrivers();
  return (
    <div className="rounded-lg border border-border p-4" data-testid="project-cloud-card">
      <h3 className="mb-3 text-sm font-medium">
        <Trans>Cloud provider</Trans>
      </h3>
      <p className="mb-4 text-xs text-muted-foreground">
        <Trans>The cloud provider and project this project's secrets live in. Used by Google Secret Manager.</Trans>
      </p>
      {drivers.length ? (
        <div className="divide-y rounded-md border">
          {drivers.map((driver) => (
            <CloudAccountRow key={String(driver.id)} projectId={String(project.id)} driver={driver} shows="project" lg />
          ))}
        </div>
      ) : (
        <p className="text-xs text-muted-foreground" data-testid="project-cloud-none">
          <Trans>No cloud provider is known to this Flowpad.</Trans>
        </p>
      )}
    </div>
  );
};
