export const tagColors = ['iris', 'blue', 'sky', 'jade', 'lime', 'amber', 'orange', 'rose', 'pink'];

/** Spread the list across the whole palette. */
export const paletteIndex = (i: number, count: number) =>
  Math.round((i * (tagColors.length - 1)) / Math.max(count - 1, 1));
