import { Trans } from '@lingui/react/macro';

/** What a project's owner agrees to by letting somebody edit it. */
export function EditorAccessNote() {
  return (
    <Trans>
      Whoever can edit the project can also publish new versions. Your deployments of it then run them with your keys,
      on your own computer too.
    </Trans>
  );
}
