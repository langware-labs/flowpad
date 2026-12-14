import { dataManager } from '../APIEntity';
import { ActionInfo } from '../models/ActionInfo';
import type { IAddressBookEntry, IChatRoom } from '../models/ChatRoom';
import { Conversation, type IConversation } from './conversation';

/** The address book: people (with their profiles) and rooms, `project`'s own first. `discover` also
 *  asks every channel for its rooms that have no conversation yet; `kind: 'room'` lists the rooms only. */
export async function addressBook(
  opts: { project?: string | null; text?: string; discover?: boolean; kind?: 'room' } = {},
): Promise<IAddressBookEntry[]> {
  const info = new ActionInfo('contacts', null, null, 'GET');
  info.queryParameters = {
    ...(opts.project ? { project: opts.project } : {}),
    ...(opts.text ? { text: opts.text } : {}),
    ...(opts.discover ? { discover: '1' } : {}),
    ...(opts.kind ? { kind: opts.kind } : {}),
  };
  const res = await dataManager.callAction<undefined, { contacts: IAddressBookEntry[] }>(info);
  return res?.contacts ?? [];
}

/** Open the conversation of a room that has none: posts `text` there and answers the new conversation. */
export async function startInRoom(room: IChatRoom, text: string, projectId?: string | null): Promise<Conversation> {
  const info = new ActionInfo('start-in-room', null, null, 'POST');
  info.bodyParameters = { channel: room.channel, address: room.address, name: room.name, text, project_id: projectId ?? undefined };
  return new Conversation((await dataManager.callAction<unknown, IConversation>(info))!);
}
