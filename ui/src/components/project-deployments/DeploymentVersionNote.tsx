import { Plural, Trans } from '@lingui/react/macro';
import type { LocalVersion } from '@sdk';

interface DeploymentVersionNoteProps {
  local: LocalVersion | null;
  /** This computer has a version the machine neither runs nor waits for. */
  newer: boolean;
  /** The last update found the machine already on the published version. */
  nothingNew: boolean;
}

/** What Update will do, when that is not plain: a newer version here, changes that hold it back, or nothing new. */
export function DeploymentVersionNote({ local, newer, nothingNew }: DeploymentVersionNoteProps) {
  const commit = local?.commit.slice(0, 8);
  const { uncommitted = 0, unpushed = 0 } = local ?? {};
  const held = uncommitted > 0 || unpushed > 0;
  if (!newer && !nothingNew && !held) return null;

  return (
    <div className="px-3.5 pb-2.5 text-xs text-muted-foreground" role="status" data-testid="deployment-version-note">
      {nothingNew && !newer && (
        <Trans>Nothing to update: the machine already runs the latest published version. </Trans>
      )}
      {newer &&
        (commit ? (
          <Trans>This computer has a newer version ({commit}) that the machine does not run. </Trans>
        ) : (
          <Trans>This computer has changes that the machine does not run. </Trans>
        ))}
      {uncommitted > 0 ? (
        <Plural
          value={uncommitted}
          one="# changed file is not committed. Commit it to publish it from here."
          other="# changed files are not committed. Commit them to publish them from here."
        />
      ) : (
        unpushed > 0 && (
          <Plural
            value={unpushed}
            one="# commit is not pushed. Push it to publish it from here."
            other="# commits are not pushed. Push them to publish them from here."
          />
        )
      )}
    </div>
  );
}
