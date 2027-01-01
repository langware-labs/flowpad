import { tabManager } from '@sdk';
import { getHistoryPosition } from '@src/navigation/history-position-store';
import { tryParseDock } from '@src/navigation/try-parse-dock';
import { closeFromUI } from '@src/tabs/close-running-tabs';
import { ViewType } from '@src/types/ViewType';

/**
 * Looking at a tag leaves nothing in the strip: when a click opens the Tags tab, going Back past that click
 * closes it again. A Tags tab that was already open is the user's and stays.
 */
let visit: { key: string; openedFrom: number } | null = null;

interface Place {
  pathname: string;
  search: string;
}

function tagTabKey({ pathname, search }: Place): string | null {
  const dock = tryParseDock(`${pathname}${search}`);
  // One hosted by a session is what its agent showed there, not a click of the user's.
  return dock?.viewType === ViewType.TAG && !dock.hostProcessId ? dock.tabHash : null;
}

/** Close the Tags tab this visit opened, if it did. */
export function endTagVisit(): void {
  const tab = visit && tabManager.findByDockKey(visit.key);
  visit = null;
  if (tab) void closeFromUI([tab]);
}

export function bindTagVisit(router: {
  subscribe(fn: (state: { historyAction: string; location: Place; navigation: { location?: Place } }) => void): () => void;
}): () => void {
  return router.subscribe(({ historyAction, location, navigation }) => {
    const { idx } = getHistoryPosition();
    if (navigation.location) {
      const key = tagTabKey(navigation.location);
      if (key && !tabManager.findByDockKey(key)) visit = { key, openedFrom: idx };
    } else if (visit && historyAction === 'POP' && idx <= visit.openedFrom && tagTabKey(location) !== visit.key) {
      endTagVisit();
    }
  });
}
