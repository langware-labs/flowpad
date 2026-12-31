import { createOverlayStore } from '@src/store/create-overlay-store';

import type { SourceAsk } from '@src/components/token-source/token-source-store';

/** The Upgrade screen's overlay store. The payload says whose turn stopped, so the other way on (the
 *  assistant's own login) can carry it on; what was spent is read from the funding record. */
const store = createOverlayStore<SourceAsk>();
export const useUpgradeStore = store.useStore;
export const openUpgradeScreen = store.open;
export const closeUpgradeScreen = store.close;
