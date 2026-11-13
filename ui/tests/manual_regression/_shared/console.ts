import type { Page } from '@playwright/test';

/** Collect the text of every `console.error` on the page (and uncaught page errors, when asked). */
export function collectConsoleErrors(page: Page, { pageErrors = false } = {}): string[] {
  const errors: string[] = [];
  page.on('console', (m) => {
    if (m.type() === 'error') errors.push(m.text());
  });
  if (pageErrors) page.on('pageerror', (e) => errors.push(e.message));
  return errors;
}

/** The messages that contain none of `patterns`. Each spec passes its own full list. */
export function excluding(messages: string[], patterns: string[]): string[] {
  return messages.filter((m) => !patterns.some((p) => m.includes(p)));
}
