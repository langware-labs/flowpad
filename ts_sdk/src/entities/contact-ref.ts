import type { EntityMember } from '../APIEntity';
import { personKeys, type IContactProfile, type PersonRef } from '../models/ContactProfile';
import { TypeId } from '../models/TypeId';
import { deploymentParticipant, type ConversationParticipant } from './conversation';

/**
 * Who a surface shows: ONE shape for every kind of contact — the address bar's chips, a roster's rows, a
 * message's sender, the Contacts dialog's lines — and the one thing a card is opened from.
 *
 * The wire keeps its own shapes: a roster row is the hub's ``Membership`` (``type``), a share payload is a
 * ``ConversationParticipant`` (``kind``). The converters below are the only place either becomes a contact.
 */
export type ContactRef = PersonContact | RoomContact | GroupContact | TeamContact | OrganizationContact | AgentContact;

export type ContactKind = ContactRef['kind'];

/** A human: a Flowpad member (hub id / email) or somebody on an outside channel (channel + address). */
export interface PersonContact extends PersonRef {
  kind: 'person';
}

/** A place on a channel several people write in: a Slack channel, a WhatsApp group. */
export interface RoomContact {
  kind: 'room';
  name?: string | null;
  channel: string;
  address: string;
}

/** The user's own local contacts group: unknown to the hub, so it is always added as its people. */
export interface GroupContact {
  kind: 'group';
  name?: string | null;
  id: string;
}

/** A hub team: joins as ONE principal, its people follow it. */
export interface TeamContact {
  kind: 'team';
  name?: string | null;
  id: string;
}

export interface OrganizationContact {
  kind: 'organization';
  name?: string | null;
  id: string;
}

/**
 * An agent. ``id`` is the principal that holds its roles (the Identity the agent signs in as), when known;
 * ``subject`` is what it acts for, ``agent-<id>`` or ``deployment-<id>`` — what its card opens.
 */
export interface AgentContact {
  kind: 'agent';
  name?: string | null;
  id?: string | null;
  subject?: string | null;
}

const TEAM = 'team';
const ORGANIZATION = 'organization';
const IDENTITY = 'identity';
const AGENT = 'agent';
const DEPLOYMENT = 'deployment';

/** A hub roster row as a contact, by its principal ``type``. A row with no type is a person. */
export function contactFromMember(m: EntityMember): ContactRef {
  const id = typeof m.id === 'string' ? m.id : '';
  const name = m.name ?? null;
  switch (m.type) {
    case TEAM:
      return { kind: 'team', id, name };
    case ORGANIZATION:
      return { kind: 'organization', id, name };
    case IDENTITY:
      return { kind: 'agent', id, name, subject: m.subject_typeid ?? null };
    case AGENT:
      // An agent that holds its roles itself (rows from before deployments): it is its own subject.
      return { kind: 'agent', id, name, subject: id ? `${AGENT}-${id}` : null };
    default:
      // A person's principal id is their hub id; a ``user`` row names it in ``id`` too.
      return { kind: 'person', user_id: m.user_id ?? (m.type === 'user' && id ? id : null), email: m.email ?? null, name };
  }
}

/** A picked participant (the address bar's output) as a contact. */
export function contactFromParticipant(p: ConversationParticipant): ContactRef {
  const typeid = typeof p.typeid === 'string' ? p.typeid : '';
  const name = p.name ?? null;
  if (p.kind === TEAM && typeid.startsWith(`${TEAM}-`)) return { kind: 'team', id: typeid.slice(TEAM.length + 1), name };
  if (p.kind === DEPLOYMENT && typeid.startsWith(`${DEPLOYMENT}-`)) return { kind: 'agent', subject: typeid, name };
  return {
    kind: 'person',
    user_id: p.user_id ?? null,
    email: p.email ?? null,
    name,
    channel: typeof p.channel === 'string' ? p.channel : null,
    address: typeof p.address === 'string' ? p.address : null,
  };
}

/**
 * A contact as what a share sends, or null for a kind that is never sent as itself (a room, a local group,
 * an agent that is not a deployment, an organization).
 */
export function contactToParticipant(c: ContactRef, roles?: string[]): ConversationParticipant | null {
  switch (c.kind) {
    case 'person':
      return {
        user_id: c.user_id ?? null,
        email: c.email ?? null,
        name: c.name ?? null,
        ...(c.channel && c.address ? { channel: c.channel, address: c.address } : {}),
        ...(roles ? { roles } : {}),
      };
    case 'team':
      return {
        kind: TEAM,
        typeid: new TypeId(TEAM, c.id).toString(),
        name: c.name ?? null,
        user_id: null,
        email: null,
        ...(roles ? { roles } : {}),
      };
    case 'agent': {
      const subject = c.subject ?? '';
      return subject.startsWith(`${DEPLOYMENT}-`)
        ? deploymentParticipant(subject.slice(DEPLOYMENT.length + 1), c.name ?? '')
        : null;
    }
    default:
      return null;
  }
}

/**
 * What tells the contacts of a list apart: a person's most telling key (`personKeys`), else (a bare name) the
 * name; every other kind by its kind and id.
 */
export function contactKey(c: ContactRef): string {
  const key = (() => {
    switch (c.kind) {
      case 'person':
        return personKeys(c)[0] || c.name || '';
      case 'room':
        return `room:${c.channel}:${c.address}`;
      case 'agent':
        return c.subject || (c.id ? `${IDENTITY}-${c.id}` : '');
      default:
        return `${c.kind}-${c.id}`;
    }
  })();
  return key.trim().toLowerCase();
}

/** A picked participant's identity key: ``contactKey`` of the contact it stands for. */
export function participantKey(p: ConversationParticipant): string {
  return contactKey(contactFromParticipant(p));
}

/** The account a picked person is kept by in a group: their Flowpad user, else their email, else the one on a
 *  channel; null for anything that is not a person. */
export function accountOf(p: ConversationParticipant): IContactProfile | null {
  const c = contactFromParticipant(p);
  if (c.kind !== 'person') return null;
  const [channel, address] = c.user_id ? ['flowpad', c.user_id] : c.email ? ['email', c.email] : [c.channel, c.address];
  return channel && address ? { channel, address, name: c.name ?? null } : null;
}

/** The person an account names, as a conversation takes them: the way back from `accountOf`. */
export function participantFromAccount({ channel, address, name }: IContactProfile): ConversationParticipant {
  const who = { name: name ?? null, user_id: null, email: null };
  if (channel === 'flowpad') return { ...who, user_id: address };
  return channel === 'email' ? { ...who, email: address } : { ...who, channel, address };
}

/** The id the hub's members endpoints take for a roster row: a person's hub id, else the principal's own id. */
export function memberPrincipalOf(c: ContactRef): string | undefined {
  if (c.kind === 'person') return c.user_id || undefined;
  if (c.kind === 'room') return undefined;
  return c.id || undefined;
}

/** A team or an organization: a group whose people are members through it. */
export function isGroupPrincipal(c: ContactRef): c is TeamContact | OrganizationContact {
  return c.kind === 'team' || c.kind === 'organization';
}

/** A team picked to join as ONE principal (``kind: 'team'``, keyed ``team-<id>``). */
export function teamAsParticipant(team: { id: string; name?: string | null }, roles?: string[]): ConversationParticipant {
  return contactToParticipant({ kind: 'team', id: team.id, name: team.name ?? null }, roles)!;
}

/** The team a picked participant stands for, or null for anything else. */
export function teamTypeIdOf(p: ConversationParticipant): TypeId | null {
  const c = contactFromParticipant(p);
  return c.kind === 'team' ? new TypeId(TEAM, c.id) : null;
}
