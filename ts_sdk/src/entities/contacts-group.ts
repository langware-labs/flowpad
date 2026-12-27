import { APIEntity, registerEntity } from '../APIEntity';
import { IEntity, EntityMerge } from '../IEntity';
import type { TypeId } from '../models/TypeId';
import type { IContactProfile } from '../models/ContactProfile';

export interface IContactsGroup extends IEntity {
  /** Display name of the contacts group. */
  name?: string | null;
  /** Its members, each by one of their accounts (`accountOf`). */
  contacts?: IContactProfile[];
  /** Frontend-computed group (auto-derived membership, e.g. an entity roster);
   *  never persisted, no edit/delete. */
  computed?: boolean;
}

// `implements IContactsGroup` only checks the class; it contributes no members, so every
// field declared solely on IContactsGroup read as "does not exist". deepAssign populates
// them from the wire — this merge makes them part of the class type.
// eslint-disable-next-line @typescript-eslint/no-empty-object-type
export interface ContactsGroup extends EntityMerge<IContactsGroup> {}

/**
 * A named, local address-book group of people, each by an account of theirs,
 * which the UI expands into individual conversation members in one click (the
 * ContactPicker offers groups above contacts). Never synced to the hub.
 *
 * Mirrors `flow_sdk.builtin.contacts_group.ContactsGroup`.
 */
@registerEntity
export class ContactsGroup extends APIEntity<ContactsGroup> implements IContactsGroup {
  contacts: IContactProfile[] = [];
  computed: boolean = false;
  static type: string = 'contacts_group';

  constructor(entity: Partial<IContactsGroup> = {}) {
    super(entity);
    this.contacts = entity.contacts ?? [];
    this.computed = entity.computed ?? false;
  }

  override async save(scope: TypeId[] | TypeId = []): Promise<ContactsGroup> {
    if (this.computed) throw new Error('Computed contacts groups cannot be saved');
    return super.save(scope);
  }
}
