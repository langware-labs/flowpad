import { Plural, Trans } from '@lingui/react/macro';
import type { LocalVersion } from '@sdk';

interface DeploymentVersionNoteProps {
  local: LocalVersion | null;
  /** This computer has a version the machine neither runs nor waits for. */
  newer: boolean;
  /** The last update found the machine already on the published version. */
  nothingNew: boolean;
}

/** What Update will do, when that is not plain: a newer version here, changes it commits and pushes, or nothing new. */
export function DeploymentVersionNote({ local, newer, nothingNew }: DeploymentVersionNoteProps) {
  const commit = local?.commit.slice(0, 8);
  const { uncommitted = 0, unpushed = 0 } = local ?? {};
  if (!newer && !nothingNew) return null;

  return (
    <div role="status" data-testid="deployment-version-note">
      {nothingNew && !newer && (
        <Trans>Nothing to update: the machine already runs the latest published version. </Trans>
      )}
      {newer &&
        (commit ? (
          <Trans>This computer has a newer version ({commit}). </Trans>
        ) : (
          <Trans>This computer has changes that the machine does not run. </Trans>
        ))}
      {uncommitted > 0 ? (
        <Plural
          value={uncommitted}
          one="Update commits and pushes # changed file."
          other="Update commits and pushes # changed files."
        />
      ) : (
        unpushed > 0 && <Plural value={unpushed} one="Update pushes # commit." other="Update pushes # commits." />
      )}
    </div>
  );
}
