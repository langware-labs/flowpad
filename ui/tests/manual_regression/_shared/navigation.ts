import type { Page } from '@playwright/test';

/**
 * Navigate inside the already-mounted SPA when possible, avoiding a full cold
 * document reload (which re-fetches every uncached Vite dev module and bloats
 * Playwright's trace buffer across serial tests). Falls back to `page.goto()`
 * when the page is not on the app origin or the mounted router is unavailable.
 */
export async function navigateInApp(page: Page, target: string): Promise<void> {
  let current: URL;
  let dest: URL;
  try {
    current = new URL(page.url());
    if (!current.protocol.startsWith('http')) {
      await page.goto(target);
      return;
    }
    dest = new URL(target, current.origin);
  } catch {
    await page.goto(target);
    return;
  }
  if (current.href === dest.href) return;
  if (current.origin !== dest.origin) {
    await page.goto(target);
    return;
  }
  const to = `${dest.pathname}${dest.search}${dest.hash}`;
  const navigated = await page
    .evaluate(async (path) => {
      const router = (window as unknown as { __flowpadRouter?: { navigate?: (to: string) => Promise<void> } })
        .__flowpadRouter;
      if (!router?.navigate) return false;
      await router.navigate(path);
      return true;
    }, to)
    .catch(() => false);
  if (!navigated) await page.goto(target);
}
