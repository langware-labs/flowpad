import { create } from 'zustand';
import type { NotificationData } from './types';

/** The notification whose details popup is open (`ErrorDetailsDialog`), or null. */
interface ErrorDetailsState {
  shown: NotificationData | null;
  open: (data: NotificationData) => void;
  close: () => void;
}

/** The details window comes over a card and gives it back: what holds the card neither closes nor shows meanwhile. */
export const useDetailsShown = () => useErrorDetailsStore((s) => s.shown !== null);
export const detailsShown = () => useErrorDetailsStore.getState().shown !== null;

export const useErrorDetailsStore = create<ErrorDetailsState>((set) => ({
  shown: null,
  open: (shown) => set({ shown }),
  close: () => set({ shown: null }),
}));
