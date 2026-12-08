/**
 * A room on a channel (a Slack channel, a WhatsApp group) — mirrors `ChatRoom`
 * (flow_sdk/schema/data_spec/chat_room_spec.py): the same shape as a `ContactProfile`, for a room.
 * `IStakeholders` is what a project keeps of both; `IAddressBookEntry` is one line of the address book.
 */
import type { IContactProfile } from './ContactProfile';

export interface IChatRoom {
  /** The conversation channel the room is on. */
  channel: string;
  /** The room as the channel addresses it: a channel id, a group id. */
  address: string;
  /** What the channel calls it, when it said. */
  name?: string | null;
}

export interface IStakeholders {
  rooms: IChatRoom[];
  profiles: IContactProfile[];
}

export type StakeholderKind = 'room' | 'person';

interface IAddressBookLine {
  name: string | null;
  /** What it is to the project asked about. */
  project: 'member' | 'stakeholder' | null;
  /** The projects it is attached to as a stakeholder. */
  projects: { id: string; name: string }[];
}

export interface IAddressBookPerson extends IAddressBookLine {
  kind: 'person';
  id: string;
  email: string | null;
  user_id: string | null;
  trusted: boolean;
  profiles: IContactProfile[];
}

export interface IAddressBookRoom extends IAddressBookLine, IChatRoom {
  kind: 'room';
  name: string | null;
  /** The conversation held in it, if it has one. */
  conversation_id: string | null;
}

/** One line of the address book (`GET graph/contacts`): a person with their profiles, or a room. */
export type IAddressBookEntry = IAddressBookPerson | IAddressBookRoom;
