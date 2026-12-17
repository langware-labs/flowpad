import { APIEntity, dataManager, isNonEmptyString, registerEntity } from '../APIEntity';
import { ActionInfo } from '../models/ActionInfo';
import { foldAddress, sameProfile, type IContactProfile } from '../models/ContactProfile';
import { EntityMerge } from '../IEntity';
import { IUser } from './user-types';
export type * from './user-types';

export const local_domain = 'local.machine';

// `implements IUser` only checks the class; it contributes no members, so every
// field declared solely on IUser read as "does not exist". deepAssign populates
// them from the wire — this merge makes them part of the class type.
// eslint-disable-next-line @typescript-eslint/no-empty-object-type
export interface User extends EntityMerge<IUser> {}

@registerEntity
export class User extends APIEntity<User> implements IUser {
  name?: string;
  email?: string;
  picture?: string;
  user_id?: string;
  last_login?: Date;
  organization_id?: string;
  organization_roles?: string[];
  onboarded?: boolean;
  occupation?: string;
  profiles: IContactProfile[];
  trusted: boolean;
  /** When each profile was linked onto this contact by a match, by `channel:address`. */
  linked_at: Record<string, string>;
  /** The user blocked this contact: their conversations are not listed. */
  blocked: boolean;
  static type: string = 'user';

  constructor(entity: Partial<IUser> = {}) {
    super(entity);
    this.name = entity.name;
    this.email = entity.email;
    this.picture = entity.picture;
    this.user_id = entity.user_id;
    this.last_login = entity.last_login;
    this.organization_id = entity.organization_id;
    this.organization_roles = entity.organization_roles;
    this.onboarded = entity.onboarded;
    this.occupation = entity.occupation;
    this.profiles = entity.profiles ?? [];
    this.trusted = entity.trusted ?? false;
    this.linked_at = entity.linked_at ?? {};
    this.blocked = entity.blocked ?? false;
  }

  /** The user adds a contact: a name with a profile (`channel` + `address`), an `email` or a hub `user_id`.
   *  `trusted` also trusts them. Answers the contact (the existing one when the person is already known). */
  static async addContact(contact: {
    name?: string;
    channel?: string;
    address?: string;
    email?: string;
    user_id?: string;
    trusted?: boolean;
  }): Promise<User> {
    const action = new ActionInfo('contact-add', null, null, 'POST');
    action.bodyParameters = contact;
    return new User((await dataManager.callAction<unknown, IUser>(action))!);
  }

  /** The user trusts this contact, or stops. Trusting runs the messages held from them. */
  async setTrusted(trusted: boolean): Promise<void> {
    await this.contactAction('trust', { trusted });
  }

  /** The user blocks this contact, or stops. Blocking ends trust; trusting lifts the block. */
  async setBlocked(blocked: boolean): Promise<void> {
    await this.contactAction('block', { blocked });
  }

  /** The user adds a way to reach this contact. */
  async addProfile(channel: string, address: string): Promise<void> {
    await this.contactAction('add-profile', { channel, address });
  }

  /** The user answers the matcher on contact `id`: `accept` (Match) moves it onto the Flowpad user it may be,
   *  else (Not them) that person is never suggested again. */
  static async answerMatch(id: string, accept: boolean): Promise<void> {
    const action = new ActionInfo('match', User.type, id, 'POST');
    action.bodyParameters = { accept };
    await dataManager.callAction<unknown, IUser>(action);
  }

  /** Whether `address` on `channel` is this contact: one of their profiles, or their email. */
  holds(channel: string, address: string): boolean {
    if (this.profiles.some((p) => sameProfile(p, channel, address))) return true;
    return !!this.email && address.includes('@') && foldAddress(this.email) === foldAddress(address);
  }

  private async contactAction(name: string, body: Record<string, unknown>): Promise<void> {
    const action = new ActionInfo(name, User.type, this.id ?? null, 'POST');
    action.bodyParameters = body;
    const result = await dataManager.callAction<unknown, IUser>(action);
    if (result) dataManager.deepAssign(this, result);
  }

  /**
   * Users without a ``name`` are typically identified by their ``email``
   * (sign-in identifier). Fall back to email when name is empty so chat
   * bubbles and member lists show ``alice@example.com`` rather than
   * ``user-04…2b``. Returns null to defer to the default chain otherwise.
   */
  override getDisplayName(): string | null {
    if (isNonEmptyString(this.name)) return null;
    if (isNonEmptyString(this.email)) return this.email;
    return null;
  }

  get isLocal(): boolean {
    if (!this.email) {
      return false;
    }
    const domain = this.email.split('@')[1];
    return domain === local_domain;
  }
}
