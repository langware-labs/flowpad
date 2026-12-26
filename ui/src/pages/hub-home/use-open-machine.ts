import { useCallback, useEffect, useRef, useState } from 'react';
import { ActionInfo, ComputeNode, dataManager } from '@sdk';
import apiClient from '@sdk/client';
import { WORKSPACE_SERVICE } from '@src/hooks/use-sandboxes';

/** The address of the person's home machine on `next`, one of its pages, once it is up: the hub makes and wakes it. */
export async function homeMachineUrl(next: string): Promise<string> {
  const { url } = await apiClient.get<{ url: string }>(
    `/api/v1/my_machine?${new URLSearchParams({ await: '1', next }).toString()}`,
  );
  return url;
}

/** One press of Open: since when it runs, and whether it failed. */
export interface MachineOpening {
  since: number;
  failed: boolean;
}

/**
 * Open cloud machines in THIS tab, from the page the person is on: the hub wakes the machine and answers with its
 * address once it serves, so the card can say "Starting" meanwhile instead of a blank or waiting page. Leaving the
 * page first keeps the machine starting, and never moves the person off where they went.
 */
export function useOpenMachine() {
  const [openings, setOpenings] = useState<Record<string, MachineOpening>>({});
  const here = useRef(true);
  useEffect(() => {
    here.current = true;
    return () => {
      here.current = false;
    };
  }, []);

  const openMachine = useCallback(async (node: ComputeNode) => {
    const since = Date.now();
    setOpenings((all) => ({ ...all, [node.id]: { since, failed: false } }));
    const info = new ActionInfo('open', ComputeNode.type, node.id, 'GET');
    info.subpath = WORKSPACE_SERVICE;
    info.queryParameters = { await: '1' };
    info.hubReflect = true;
    try {
      const door = await dataManager.callAction<undefined, { url: string } | undefined>(info);
      if (!door?.url) throw new Error('the machine gave no address');
      if (here.current) window.location.assign(door.url);
    } catch (error) {
      console.error('[useOpenMachine] could not open the machine', error);
      if (here.current) setOpenings((all) => ({ ...all, [node.id]: { since, failed: true } }));
    }
  }, []);

  return { openings, openMachine };
}
