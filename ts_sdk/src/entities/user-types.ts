/**
 * The wire shape of a user row, separate from the User class that hydrates it.
 * See the layering rule in `entities/compute-node/compute-node-types.ts`.
 */
import { IEntity } from '../IEntity';
import type { IContactProfile } from '../models/ContactProfile';

export interface IUser extends IEntity {
  name?: string;
  email?: string;
  picture?: string;
  /**
   * Foreign hub/cloud identity of a contact, distinct from the local entity
   * ``id``. Lets a contact exist by hub id with no email. The local desktop
   * user leaves this undefined (its own ``id`` is authoritative).
   */
  user_id?: string;
  last_login?: Date;
  /** Optional cloud organization the user belongs to (hub-authoritative). */
  organization_id?: string;
  /** The user's role on that organization. Defaults to "member". */
  organization_roles?: string[];
  /** Whether the user finished onboarding. Backend `onboarded: bool` (default
   *  false) — see `flow_sdk/builtin/user.py`. */
  onboarded?: boolean;
  /** What the person does, set by the welcome journey. Backend `occupation: str | None`. */
  occupation?: string;
  /** How this contact is reached on each channel; added by the user, private to this machine. */
  profiles?: IContactProfile[];
  /** Every key this person is known by (`personKeys`), computed by the backend from the three above. */
  person_keys?: string[];
  /** The user trusts this contact: their messages may be classified and may start automations. */
  trusted?: boolean;
  linked_at?: Record<string, string>;
  /** The user blocked this contact: the conversations only blocked contacts wrote in are not listed. */
  blocked?: boolean;
}
