/**
 * Custom view types supported in the editor and result cards
 */
export const CUSTOM_VIEW = {
  markdown: 'markdown',
  html: 'html',
} as const;

/**
 * Check if a language has a custom view available
 */
export const isCustomViewAvailable = (language: string): boolean => {
  return language in CUSTOM_VIEW;
};
