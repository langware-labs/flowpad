import { useMemo } from 'react';
import { useLingui } from '@lingui/react/macro';

import type { MemberActions } from '@src/components/organization/member-list';
import { errorMessage } from '@src/lib/error-message';
import { notify } from '@src/notifications';

/**
 * The role change and the removal of a member list. A failure is surfaced, not swallowed: these
 * are deliberate page-like surfaces, and a refused change (the hub's can_assign ceiling -> 403) is
 * exactly what the person needs to be told.
 */
export function useMemberActions(
  setRole: MemberActions['onSetRole'],
  removeMember: MemberActions['onRemove'],
  removeTitle: string,
  idPrefix: string,
): MemberActions {
  const { t } = useLingui();
  return useMemo(() => {
    const told = async (change: () => Promise<void>, title: string, id: string) => {
      try {
        await change();
      } catch (err) {
        notify.error({ title, message: errorMessage(err, t`Unknown error.`), id: `${idPrefix}-${id}` });
      }
    };
    return {
      onSetRole: (principalId, role) => told(() => setRole(principalId, role), t`Could not change role`, 'role'),
      onRemove: (principalId) => told(() => removeMember(principalId), removeTitle, 'remove'),
    };
  }, [removeMember, setRole, t, removeTitle, idPrefix]);
}
