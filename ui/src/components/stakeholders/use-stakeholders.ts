import { useCallback, useEffect, useMemo, useState } from 'react';
import { addressBook, foldAddress, type IAddressBookEntry, type IChatRoom, type Project, type StakeholderKind } from '@sdk';
import { useProjects } from '@src/hooks/use-projects';

const key = (kind: StakeholderKind, entry: Pick<IChatRoom, 'channel' | 'address'>) =>
  `${kind}|${entry.channel}|${foldAddress(entry.address)}`;

/** Every project, and which of them hold a room or a person's profiles as a stakeholder. */
export function useStakeholderProjects(enabled = true) {
  const { projects = [] } = useProjects({ enabled });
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
 *  to `project`; with `discover`, also the rooms a channel can post in that have no conversation yet. */
export function useAddressBook(opts: { project?: string | null; discover?: boolean; enabled?: boolean }) {
  const { project = null, discover = false, enabled = true } = opts;
  const [entries, setEntries] = useState<IAddressBookEntry[]>([]);
  useEffect(() => {
    if (!enabled) return;
    let current = true;
    void addressBook({ project, discover })
      .then((found) => current && setEntries(found))
      .catch(() => current && setEntries([]));
    return () => {
      current = false;
    };
  }, [enabled, project, discover]);
  const rooms = useMemo(() => entries.filter((e) => e.kind === 'room'), [entries]);
  return { entries, rooms };
}
