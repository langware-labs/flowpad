import { i18n } from '@lingui/core';

/** "Codex, OpenCode and Others", in the reader's language. */
export const listOf = (names: string[]): string =>
  // en-GB: "a, b and c", as the app writes it, with no comma before the "and".
  new Intl.ListFormat(i18n.locale.startsWith('en') ? 'en-GB' : i18n.locale || undefined, {
    type: 'conjunction',
  }).format(names);
