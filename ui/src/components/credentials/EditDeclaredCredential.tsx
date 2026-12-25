import { useLingui } from '@lingui/react/macro';
import { useMemo, useState } from 'react';

import { notify } from '@src/notifications';

import { editDraft } from './credential-draft';
import { CredentialDialog } from './CredentialDialog';
import { CredentialEditDialog } from './CredentialEditDialog';
import { useCredentials } from './use-credentials';

/** The form of one credential the project declares, opened where its values are asked for: the keys first, the
 *  whole definition from there. What it reads is fetched only while it is open. */
export function EditDeclaredCredential({
  typeid,
  projectId,
  onClose,
  onSaved,
  onRefreshed,
}: {
  typeid?: string | null;
  projectId: string;
  onClose: () => void;
  onSaved: () => void;
  /** A key was set or tested. */
  onRefreshed: () => void;
}) {
  const { t } = useLingui();
  const { status, ready, refresh } = useCredentials(projectId);
  // Keys first; the full definition form opens from Instructions → Edit.
  const [definition, setDefinition] = useState(false);
  const row = status.credentials.find((c) => c.typeid === typeid);
  const draft = useMemo(() => (row ? editDraft(row) : null), [row]);
  if (!ready || !row || !draft) return null;
  if (!definition)
    return (
      <CredentialEditDialog
        row={row}
        status={status}
        projectId={projectId}
        onClose={onSaved}
        onChanged={async () => {
          await refresh();
          onRefreshed();
        }}
        onEditDefinition={() => setDefinition(true)}
      />
    );
  return (
    <CredentialDialog
      draft={draft}
      projectId={projectId}
      status={status}
      onRefresh={refresh}
      onClose={onClose}
      onSaved={async (saved) => {
        await refresh();
        notify.success({ title: t`${saved.title} saved` });
        onSaved();
      }}
    />
  );
}
