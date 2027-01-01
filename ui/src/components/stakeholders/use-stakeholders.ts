import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  addressBook,
  dataContext,
  foldAddress,
  type IAddressBookEntry,
  type IAddressBookRoom,
  type IChatRoom,
  type Project,
  type StakeholderKind,
} from '@sdk';
import { useProjects } from '@src/hooks/use-projects';

const key = (kind: StakeholderKind, entry: Pick<IChatRoom, 'channel' | 'address'>) =>
  `${kind}|${entry.channel}|${foldAddress(entry.address)}`;

/** Rooms and stakeholders are kept on the person's own computer: a hub page has neither. */
export const hasStakeholders = () => dataContext.caps.localFiles;

/** Every project, and which of them hold a room or a person's profiles as a stakeholder. Nothing on a hub page. */
export function useStakeholderProjects(enabled = true) {
  const { projects = [] } = useProjects({ enabled: enabled && hasStakeholders() });
  const holders = useMemo(() => {
    const index = new Map<string, Project[]>();
    for (const p of projects) {
      const held = [
        ...(p.stakeholders?.rooms ?? []).map((r) => key('room', r)),
        ...(p.stakeholders?.profiles ?? []).map((r) => key('person', r)),
      ];
      for (const k of held) index.set(k, [...(index.get(k) ?? []), p]);
    }
    return index;
  }, [projects]);
  const holding = useCallback(
    (kind: StakeholderKind, entries: Pick<IChatRoom, 'channel' | 'address'>[]): Project[] => [
      ...new Set(holders.size ? entries.flatMap((e) => holders.get(key(kind, e)) ?? []) : []),
    ],
    [holders],
  );
  return { projects, holding };
}

/** The address book as the backend answers it (`GET graph/contacts`): people and rooms, with what each is
 *  to `project`; with `discover`, also the rooms a channel can post in that have no conversation yet; of
 *  `channel` only when given; with `kind: 'room'`, the rooms only. Nothing on a hub page. */
export function useAddressBook(opts: { project?: string | null; discover?: boolean; channel?: string; kind?: 'room'; enabled?: boolean }) {
  const { project = null, discover = false, channel, kind, enabled = true } = opts;
  const [entries, setEntries] = useState<IAddressBookEntry[]>([]);
  useEffect(() => {
    if (!enabled || !hasStakeholders()) return;
    let current = true;
    void addressBook({ project, discover, channel, kind })
      .then((found) => current && setEntries(found))
      .catch(() => current && setEntries([]));
    return () => {
      current = false;
    };
  }, [enabled, project, discover, channel, kind]);
  const rooms = useMemo(() => entries.filter((e): e is IAddressBookRoom => e.kind === 'room'), [entries]);
  return { entries, rooms };
}

/** The rooms naming `query` (by name or address). */
export function filterRooms<R extends IChatRoom>(rooms: R[], query: string): R[] {
  const q = query.trim().toLowerCase();
  return q ? rooms.filter((r) => `${r.name ?? ''} ${r.address}`.toLowerCase().includes(q)) : rooms;
}
