/**
 * Which roles the caller may give a roster row (what the row IS comes from ``contactFromMember``).
 *
 * Plain functions, out of `member-list.tsx` so that file exports only components — a non-component
 * export there breaks React Fast Refresh.
 */
import { canManageRoles, contactFromMember, grantableRoleSet, isGroupPrincipal, withoutGuest, type EntityMember } from '@sdk';

import { assignableRoles } from '@src/components/conversation/participant-display';

/**
 * Roles the caller may assign to this row.
 *
 * Delegates to the shared ``assignableRoles`` for people. Group rows need their
 * own path because that helper bails on a missing ``user_id``  — correctly, since
 * for a conversation such a row is a pending email invite that cannot be re-roled
 * by id. A group row is the opposite: it has no ``user_id`` by nature and is
 * always re-rolable, and it can never be "self", so the role-set grant policy applies.
 */
export function assignableRolesForMember(me: EntityMember | null | undefined, member: EntityMember): string[] {
  if (!isGroupPrincipal(contactFromMember(member))) return assignableRoles(me as never, member as never);
  const heldRoles = me?.roles ?? [];
  return canManageRoles(heldRoles, member.roles ?? []) ? withoutGuest(grantableRoleSet(heldRoles)) : [];
}
