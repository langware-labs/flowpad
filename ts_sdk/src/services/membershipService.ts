import { ROLE_GRANTS, withoutGuest } from '../models/roles';
import { makeObservable, observable, reaction, runInAction } from 'mobx';
import { dataManager } from '../APIEntity';
import { EntityTypes } from '../schema/types';
import { dataContext, TypeId } from '../FlowSync';
import { ActionInfo, Membership } from '../models';

/**
 * Direct member selector — one of these keys identifies the member to act on.
 * Supersedes the legacy ``{member_through, value}`` envelope on both the remove
 * (DELETE) and role-update (PUT) paths: the discriminator was redundant since
 * the hub immediately fanned ``value`` back out into exactly these fields. The
 * 95% case is just ``{user_id}``. The hub still tolerates the old envelope.
 */
interface MembershipIdentifiers {
  user_id?: string;
  user_email?: string;
  invitation_id?: string;
}

class MembershipService {
  activeWorkspaceMemberships: Membership[] = [];
  activeEntityMemberships: Membership[] = [];

  constructor() {
    makeObservable(this, {
      activeWorkspaceMemberships: observable,
      activeEntityMemberships: observable,
    });
    reaction(
      () => dataContext.activeEntity,
      () => this.recalculateActiveEntityMemberships(),
    );
    reaction(
      () => dataContext.workspace,
      () => this.recalculateActiveWorkspaceMemberships(),
    );
  }

  async fetchMemberships(entity_typeId: TypeId): Promise<Membership[]> {
    if (entity_typeId.type == EntityTypes.Workspace) {
      const workspace = dataManager.getByTypeIdFromCache(entity_typeId);
      const roles = workspace?.expand?.roles;
      if (!roles?.length) {
        return [] as Membership[];
      }
    }

    try {
      return await this.readMemberships(entity_typeId, false);
    } catch (error) {
      console.error('Failed to fetch memberships', error);
      return [];
    }
  }

  /** A failed roster is unknown membership, never proof that nobody belongs. */
  async fetchMembershipsStrict(entityTypeId: TypeId): Promise<Membership[]> {
    return this.readMemberships(entityTypeId, true);
  }

  private async readMemberships(entityTypeId: TypeId, requireAuthoritative: boolean): Promise<Membership[]> {
    const actionInfo = new ActionInfo('members', entityTypeId.type, entityTypeId.id, 'GET');
    actionInfo.hubReflect = true;
    if (requireAuthoritative) actionInfo.queryParameters = { require_authoritative: true };
    const roster = await dataManager.callAction<undefined, Membership[]>(actionInfo);
    if (!Array.isArray(roster)) throw new Error('The server did not return project members.');
    // Desktop reflection normalizes hub user_email/user_name into email/name.
    // Restore the membership service's public shape for all roster consumers.
    return roster.map((member) => {
      const reflected = member as Membership & { email?: string; name?: string };
      return {
        ...member,
        user_email: member.user_email ?? reflected.email ?? '',
        user_name: member.user_name ?? reflected.name,
      };
    });
  }

  /** Grantable choices from the generated canonical hub role registry (``guest`` is the hub's to grant). */
  async fetchShareRoles(): Promise<string[]> {
    return withoutGuest(ROLE_GRANTS.owner);
  }

  /** Pick the single identifier key for a member — the body shape for the
   * remove (DELETE) and role-update (PUT) paths. */
  determineMembershipIdentifiers(membership: Membership): MembershipIdentifiers {
    if (membership.user_id) {
      return { user_id: membership.user_id };
    } else if (membership.user_email) {
      return { user_email: membership.user_email };
    } else if (membership.invitation_id) {
      return { invitation_id: membership.invitation_id };
    } else {
      throw new Error('No valid membership identifier could be determined');
    }
  }

  recalculateActiveEntityMemberships() {
    if (!dataContext.activeEntity?.saved) {
      this.activeEntityMemberships = [];
      return;
    }

    const fetchMembershipsOfActiveEntity = dataContext.activeEntity.typeId;
    void this.fetchMemberships(fetchMembershipsOfActiveEntity).then((memberships) => {
      runInAction(() => {
        if (!dataContext.activeEntity?.typeId) {
          return;
        }
        if (fetchMembershipsOfActiveEntity.equals(dataContext.activeEntity.typeId)) {
          this.activeEntityMemberships = memberships ?? [];
        }
      });
    });
  }

  recalculateActiveWorkspaceMemberships() {
    if (!dataContext.workspace?.saved) {
      this.activeEntityMemberships = [];
      return;
    }

    const fetchMembersForWorkspace = dataContext.workspace.typeId;
    void this.fetchMemberships(fetchMembersForWorkspace).then((memberships) => {
      runInAction(() => {
        if (!dataContext.workspace?.saved) {
          return;
        }
        if (fetchMembersForWorkspace.equals(dataContext.workspace.typeId)) {
          this.activeWorkspaceMemberships = memberships ?? [];
        }
      });
    });
  }
}

export const membershipService = new MembershipService();
