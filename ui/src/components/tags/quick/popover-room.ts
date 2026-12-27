/**
 * For a popover that grows once it is open. Capped by the room on the LARGER side (24px: the gaps to its anchor and to
 * the window's edge, on both sides). Capped by the side it is on, it always fits there, so it never moves to where
 * there is room.
 */
export const POPOVER_ROOM =
  'flex flex-col max-h-[max(var(--radix-popover-content-available-height),var(--vvh)_-_var(--radix-popover-content-available-height)_-_var(--radix-popover-trigger-height)_-_24px)]';
