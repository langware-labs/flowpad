/**
 * Dock sweep — see dock_sweep.md.
 *
 * Every agent-addressable screen, in every shipped view mode, driven through
 * the REAL control plane (`flow navigate view` as a subprocess) rather than
 * `page.goto`. The api-tier sweep proves the address is CARRIED; this proves
 * the dock it names RENDERS.
 *
 * ONE rule, not a taxonomy: ask the control plane, then assert what it said.
 *
 *   exit 0 → the address resolved; the dock must render in every mode.
 *   exit 4 → its referent does not exist here; the browser must NOT move.
 *
 * The fixture's ids are illustrative by design — it pins URL grammar, not a
 * populated instance — so both outcomes are expected and both are meaningful.
 * Deriving which is which from the CLI's own exit code (rather than from a copy
 * of the backend's entity rules) is what keeps this test from drifting away
 * from the thing it tests.
 */
import { execFileSync } from 'child_process';
import fs from 'fs';
import path from 'path';
import { expect, test } from '@playwright/test';
import type { QaViewMode } from '../_shared/view-mode';
import { apiOrigin } from '../_shared/api';
import { awaitSteerable, flow as runFlow } from '../_shared/control-plane';

// ESM scope: no `__dirname`. Derive it from this module's own URL.
const HERE = path.dirname(new URL(import.meta.url).pathname);
const REPO_ROOT = path.resolve(HERE, '../../../..');
const INSTANCE = process.env.FLOW_INSTANCE || 'dock7';
// Resolve the backend the way every other manual-regression file does
// (FLOW_INSTANCE -> .env.<instance>.local, then LOCAL_SERVER_PORT). A literal
// port here silently pointed the sweep at whatever happened to own :6007.
const BACKEND = process.env.DOCK_SWEEP_BACKEND || apiOrigin();

// Read rather than `import`: Playwright runs these as ESM, where a JSON import
// needs an import attribute Node's loader rejects here.
const contract = JSON.parse(
  fs.readFileSync(path.join(REPO_ROOT, 'tests/fixtures/dock_address_contract.json'), 'utf8'),
) as { url_cases: UrlCase[] };

/**
 * Since 2026-10-11 only a session dock carries a view mode (docs/viewmodes.md,
 * `DockPointer.carriesViewMode`); every other page has one look, `UNSTATED_VIEW_MODE`
 * = Vibe. A page is therefore swept once and must render as Vibe; a session dock
 * must render in one of the shipped modes, vibe / standard / advanced (which one is
 * the session's own memory; `dev` is a hidden developer skin).
 */
const SESSION_VIEWS = new Set(['shell', 'vibe']);
const PAGE_LOOK: QaViewMode = 'vibe';

/**
 * Exceptions this HEADLESS environment produces regardless of app correctness:
 * Chromium without a GPU returns null from `getContext('webgl')`, so every
 * WebGL-backed graph view throws on `getParameter`. Filtered narrowly, so a
 * real exception in those views still fails.
 */
const HEADLESS_WEBGL = /getParameter|WebGL|webgl/;

/** An option value that is an entity id — the fixture's ids are invented, so nothing answers to them. */
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

type UrlCase = {
  name: string;
  view_type: string;
  pointer?: string;
  options?: Record<string, string>;
  layout?: string;
  page?: string;
  base?: string;
  url: string;
};

function addressOf(c: UrlCase): string {
  const query = c.options
    ? `?${Object.entries(c.options)
        .map(([k, v]) => `${k}=${v}`)
        .join('&')}`
    : '';
  return `${c.view_type}${c.pointer ? `/${c.pointer}` : ''}${query}`;
}

const cases = contract.url_cases.filter(
  (c) => !c.base && (c.layout ?? 'dock') === 'dock' && (c.page ?? 'desk') === 'desk',
);

/** Run a flow CLI verb against the sweep instance. */
const flow = (args: string[]) => runFlow(args, INSTANCE);

/** The ids of every tab open on the sweep instance. */
async function openTabIds(): Promise<string[]> {
  const res = await fetch(`${BACKEND}/api/v1/graph/tab/list_all`);
  expect(res.ok, `tab/list_all: HTTP ${res.status}`).toBe(true);
  return ((await res.json()) as { data: { tabs: { id: string }[] } }).data.tabs.map((tab) => tab.id);
}

test.describe('dock sweep', () => {
  test.beforeAll(() => {
    // Fail loudly rather than sweep against the wrong (or no) backend.
    const probe = flow(['schema', 'views']);
    expect(probe.code, `flow schema views failed on instance '${INSTANCE}': ${probe.out}`).toBe(0);
    expect(cases.length).toBeGreaterThan(20);
  });

  for (const c of cases) {
    test(`${c.view_type}: ${c.name}`, async ({ page }) => {
      const address = addressOf(c);
      const exceptions: string[] = [];
      const badResponses: string[] = [];
      page.on('pageerror', (e) => exceptions.push(e.message));
      page.on('response', (r) => {
        if (r.status() >= 400 && r.url().includes('/api/v1/')) badResponses.push(`${r.status()} ${r.url()}`);
      });

      {
        // Park somewhere neutral first, so the tab this navigate steers is the
        // one under test. A page states no mode, so none is put on the address.
        await page.goto('/dock/desktop');
        await expect(page.locator('html')).toHaveAttribute('data-view', PAGE_LOOK);
        // `data-view` proves the page rendered, not that the backend can steer
        // it: the navigate targets the tab's WebSocket registration, which lands
        // after first paint (see awaitSteerable for why one 200 is not enough).
        await awaitSteerable(page, BACKEND);

        const res = flow(['navigate', 'view', address]);

        if (res.code === 4) {
          // The guard, from the outside: an address naming something that does
          // not exist is refused, and the user stays where they were.
          await expect.poll(() => new URL(page.url()).pathname).toContain('/desktop');
        } else {
          expect(res.code, `flow navigate view ${address} → ${res.out}`).toBe(0);
          // The view type is the stable part of the URL; pointers get
          // canonicalized (scope seeding, redirects), so asserting the whole path
          // would be brittle.
          await expect
            .poll(() => new URL(page.url()).pathname, { timeout: 15_000 })
            .toContain(`/${c.view_type}`);
          await expect(page.getByTestId('dock-load-error')).toHaveCount(0);
          if (SESSION_VIEWS.has(c.view_type)) {
            await expect(page.locator('html')).toHaveAttribute('data-view', /^(vibe|standard|advanced)$/);
          } else {
            await expect(page.locator('html')).toHaveAttribute('data-view', PAGE_LOOK);
          }
        }
      }

      expect(
        exceptions.filter((e) => !HEADLESS_WEBGL.test(e)),
        `uncaught exceptions for ${address}`,
      ).toEqual([]);
      // Only a POINTERLESS address names nothing external, so only it has
      // nothing legitimate to 404 on. A pointer-bearing address refers to
      // content the fixture invents, and its absence is correct behaviour.
      // An option can name content too (`automations?trigger=<id>`): a 404 on
      // exactly the id the address invents is that same correct absence, and
      // nothing else is excused. Asked of the hub, that absence is a 403: the
      // hub's authorizer answers a missing target as forbidden, so a 403 does
      // not tell an outsider whether an id exists.
      if (!c.pointer) {
        const invented = Object.values(c.options ?? {}).filter((v) => UUID.test(v));
        const unexpected = badResponses.filter(
          (r) => !(/^40[34] /.test(r) && invented.some((id) => r.includes(`/${id}`))),
        );
        expect(unexpected, `failed API requests for ${address}`).toEqual([]);
      }
    });
  }

  // The shows below really open tabs, beside a process made for them. Both go when the test ends, however it
  // ends: a hook has a budget of its own, so a sweep that timed out is cleaned up too.
  let tabsBefore: Set<string> | null = null;
  let processId = '';
  test.afterEach(async () => {
    if (!tabsBefore) return;
    const opened = (await openTabIds()).filter((id) => !tabsBefore?.has(id));
    tabsBefore = null;
    if (opened.length) {
      const closed = await fetch(`${BACKEND}/api/v1/graph/tab/close_many`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ tab_ids: opened }),
      });
      expect(closed.ok, `tab/close_many: HTTP ${closed.status}`).toBe(true);
    }
    if (processId) {
      const removed = await fetch(`${BACKEND}/api/v1/graph/agentic_process/${processId}`, { method: 'DELETE' });
      expect(removed.ok, `delete process ${processId}: HTTP ${removed.status}`).toBe(true);
    }
  });

  test('show mints a tab exactly when can_be_tab says so', async ({ page }) => {
    tabsBefore = new Set(await openTabIds());
    // `flow show` answers `no_browser` unless a tab is connected to place the result in.
    await page.goto('/dock/desktop');
    await awaitSteerable(page, BACKEND);

    // `flow show` is process-scoped by contract, so it needs a process to
    // belong to — the same one a worker would be running inside.
    const created = execFileSync(
      'curl',
      [
        '-s',
        '-X',
        'POST',
        `${BACKEND}/api/v1/graph/agentic_process`,
        '-H',
        'Content-Type: application/json',
        '-d',
        '{"pty_mode": false, "visible": false}',
      ],
      { encoding: 'utf8' },
    );
    processId = (JSON.parse(created).data || {}).id as string;
    expect(processId, `could not create a process on ${BACKEND}: ${created}`).toBeTruthy();

    const views = JSON.parse(flow(['schema', 'views']).out) as {
      views: Array<{ view_type: string; can_be_tab: boolean }>;
    };
    const byView = new Map(views.views.map((v) => [v.view_type, v]));

    for (const c of cases) {
      const res = flow(['show', 'view', addressOf(c), '--process', processId]);
      if (res.code === 4) continue; // referent absent — covered above
      expect(res.code, `flow show view ${addressOf(c)} → ${res.out}`).toBe(0);
      expect(byView.get(c.view_type)?.can_be_tab, `${c.view_type} can_be_tab`).toBe(true);
    }
  });
});
