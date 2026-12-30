/**
 * Every dock view, through the REAL dispatcher (docs/navigation/dock-loading.md).
 *
 * One row per URL family: the shared grammar fixture's `url_cases`
 * (tests/fixtures/dock_address_contract.json) plus a bare row for every
 * `ViewType` the fixture has no case for. The coverage guard fails when a new
 * view type ships without a row — "every loader is tested" is enforced, not hoped.
 *
 * Per row:
 *   I1  the loader settles (a thrown non-redirect is a bug: failures render via
 *       the dock-load-error store, they don't throw out of the router);
 *   I2  at most ONE redirect, and its target settles without redirecting again;
 *   I4  a warm visit (the same URL again) makes no blocking backend request —
 *       only fire-and-forget recency stamps.
 *
 * The world: one project with a compute node, a plain shell, an agentic process
 * with its PTY shell, all cached and loaded; tabs live in an in-memory tab store.
 * Pointers naming entities the world lacks resolve like a 404 would.
 */
import contract from '../../../../tests/fixtures/dock_address_contract.json';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@sdk', async (orig) => ({ ...(await orig<typeof import('@sdk')>()), initSdk: vi.fn(async () => {}) }));

import { AgenticProcess, ComputeNode, Project, ServiceEndpoint, Shell, tabManager, WebApp } from '@sdk';
import { ViewType } from '@src/types/ViewType';
import { DockPointer } from '@src/navigation/DockPointer';
import { getDockLoadError } from '@src/routes/loaders/dock-load-error-store';
import { resetTabContentLifecycleForTests } from '@src/tabs/tab-content-lifecycle';
import { resetAgentAutoLaunchForTests } from '@src/agents/agent-auto-launch-redirect';
import {
  blockingRequests,
  fakeTabStore,
  recordRequests,
  runDockLoader,
  seedBootstrap,
  type RecordedRequest,
} from '../../utils/dock-loader-harness';

const P = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
const CN = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb';
const SHELL = 'cccccccc-cccc-4ccc-8ccc-cccccccccccc';
const PROC = 'dddddddd-dddd-4ddd-8ddd-dddddddddddd';
const PROC_SHELL = 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee';
/** A webapp asset, and the audience proxy that serves it at a route. */
const WEBAPP = 'f0f0f0f0-f0f0-4f0f-8f0f-f0f0f0f0f0f0';
const PROXY = 'abababab-abab-4bab-8bab-abababababab';
/** A second project, and a webapp asset it owns — the cross-project case. */
const Q = '12121212-1212-4212-8212-121212121212';
const Q_WEBAPP = '34343434-3434-4434-8434-343434343434';
const Q_ROW = { id: Q, name: 'q', fs_storage_mount_path: '/w/q' };
/** The world's one project — seeded into the cache and served as the project list. */
const PROJECT_ROW = { id: P, name: 'p', fs_storage_mount_path: '/w/p' };

interface Row {
  name: string;
  url: string;
}

type UrlCase = { name: string; view_type: string; url: string; layout?: string; page?: string; legacy?: boolean };

const fixtureRows: Row[] = (contract.url_cases as UrlCase[])
  // Hub-page rows need the hub runtime (isHubOnly); /dev is the legacy developer layout.
  // A `legacy` spelling is a canonicalize case (tests/unit/dock-loader/canonicalize.test.ts),
  // not a URL family: its scoped twin is a world row below.
  .filter((c) => c.page !== 'hub' && c.layout !== 'dev' && !c.url.startsWith('/agent/') && !c.legacy)
  .map((c) => ({ name: `${c.view_type}: ${c.name}`, url: c.url }));

/** Our world's own entities, so pointer rows resolve something real. */
const worldRows: Row[] = [
  { name: 'shell: a plain shell', url: `/dock/shell/shell-${SHELL}` },
  { name: 'shell: an agentic process with no scope (aligned to its project)', url: `/dock/shell/agentic_process-${PROC}` },
  { name: "shell: a plain shell a process owns (its URL is the process's)", url: `/dock/shell/shell-${PROC_SHELL}` },
  {
    name: 'shell: an agentic process (scoped)',
    url: `/dock/shell/agentic_process-${PROC}?scope-mode=project&scope-activeProjectId=${P}`,
  },
  {
    name: 'project: a markdown asset opened from a terminal link (the 2026-09-27 repro)',
    url: `/dock/project/${P}/editor/markdown/vfs/compute_node-%40local/w/p/report.md`,
  },
  {
    // A chart is a folder-layout asset: the editor URL names the folder, the format picks the view.
    name: 'project: a chart asset folder',
    url: `/dock/project/${P}/editor/chart/vfs/compute_node-%40local/w/p/agentic-assets/chart/login-flow`,
  },
  {
    // A chart found under docs/ (a CHART.md folder) opens through the same editor route.
    name: 'project: a chart asset folder under docs/',
    url: `/dock/project/${P}/editor/chart/vfs/compute_node-%40local/w/p/docs/network/acme-net`,
  },
  // An app is brought up by its own lifecycle record, in the VIEW (useAppLifecycle) — never in the loader.
  { name: 'app: a webapp asset', url: `/dock/app/micro_app-${WEBAPP}` },
  { name: "app: a webapp asset of ANOTHER project (enters that project)", url: `/dock/app/micro_app-${Q_WEBAPP}` },
  { name: 'app: a route of an audience proxy', url: `/dock/app/service_endpoint-${PROXY}?route=sales` },
  { name: 'project: the project page', url: `/dock/project/${P}` },
  { name: 'project: the project setup page (Project Home ☰ → Project setup)', url: `/dock/project/${P}/project-setup` },
  {
    // An agent's "Deploy" lands here with the agent preset; a row opens one deployment by the URL.
    name: 'project: the project deployments page, on a deployment / with a main agent preset',
    url: `/dock/project/${P}/project-deployments?deployment=${PROC}&deploy_main_agent=${PROC}`,
  },
  { name: 'project: a plugin the project makes, on its checks', url: `/dock/project/${P}/project-plugins?plugin=${PROC}&tab=checks` },
  { name: 'vibe: an agentic process as the Vibe host (aligned to its project)', url: `/dock/vibe/agentic_process-${PROC}` },
  {
    name: 'vibe: an agentic process as the Vibe host (scoped)',
    url: `/dock/vibe/agentic_process-${PROC}?scope-mode=project&scope-activeProjectId=${P}`,
  },
  {
    name: 'shell: the old Vibe spelling redirects once to the Vibe host',
    url: `/dock/shell/agentic_process-${PROC}?viewMode=vibe&scope-mode=project&scope-activeProjectId=${P}`,
  },
  {
    // The 2026-11-01 "no selected tab": a typeid asset URL stayed on `assets|all`.
    name: "assets: a typeid asset URL redirects to its own project's document tab",
    url: `/dock/assets/editor/app/typeid/micro_app-${WEBAPP}`,
  },
  {
    name: "assets: a typeid asset of ANOTHER project redirects to that project's document tab",
    url: `/dock/assets/editor/app/typeid/micro_app-${Q_WEBAPP}`,
  },
  {
    // The entity's asset_ref is the REAL path; the URL spells it through a symlink
    // (macOS tmp: /var → /private/var). Warm must still ask nothing.
    name: 'project: an indexed document whose URL path is a symlink of its asset_ref',
    url: `/dock/project/${P}/editor/markdown/vfs/compute_node-%40local/var/w/indexed.md`,
  },
];

const coveredByRows = new Set(
  [...fixtureRows, ...worldRows].map((r) => new URL(r.url, 'http://x').pathname.split('/')[2]),
);
const retired = new Set(Object.keys(contract.retired_views ?? {}));
/** A bare `/dock/<view>` row for every view type nothing above exercises. */
const bareRows: Row[] = Object.values(ViewType)
  .filter((vt) => !coveredByRows.has(vt) && !retired.has(vt))
  .map((vt) => ({ name: `${vt}: bare`, url: `/dock/${vt}` }));

const ROWS: Row[] = [...fixtureRows, ...worldRows, ...bareRows];

function seedWorld(): void {
  seedBootstrap({ default_compute_node: { type: ComputeNode.type, id: CN } });
  new Project({ ...PROJECT_ROW } as never).markAsExpanded();
  new Project({ ...Q_ROW } as never).markAsExpanded();
  new ComputeNode({ id: CN, name: 'local' } as never).markAsExpanded();
  new WebApp({ id: Q_WEBAPP, name: 'q-app', project_id: Q, lifecycle: { webapp_id: Q_WEBAPP, state: 'up' } } as never).markAsExpanded();
  new Shell({ id: SHELL, project_id: P, workdir: '/w/p' } as never).markAsExpanded();
  new Shell({ id: PROC_SHELL, project_id: P, agentic_process_id: PROC } as never).markAsExpanded();
  new AgenticProcess({
    id: PROC,
    project_id: P,
    shell_id: PROC_SHELL,
    pty_mode: true,
    visible: true,
  } as never).markAsExpanded();
  new WebApp({
    id: WEBAPP,
    name: 'sales',
    project_id: P,
    lifecycle: { webapp_id: WEBAPP, state: 'up' },
  } as never).markAsExpanded();
  new ServiceEndpoint({
    id: PROXY,
    name: 'app',
    subkind: 'app',
    project_id: P,
    protocol: { spec_kind: 'web.app', entry: 'index.html' },
    backend: {
      type: 'routed',
      routes: { sales: { backend: { type: 'proxy', port: 4400 }, webapp_id: WEBAPP, artifact_id: null } },
    },
  } as never).markAsExpanded();
}

/** `/assets/entity`: the indexed document, stored under its real (non-symlink) path. */
const indexedDocument = (req: RecordedRequest) =>
  req.path === '/assets/entity'
    ? { type: 'markdown', id: 'f1e2d3c4-b5a6-4978-8a9b-0c1d2e3f4a5b', project_id: P, asset_ref: '/private/var/w/indexed.md' }
    : undefined;

/** The project's wiki (the backend gets-or-creates it). */
const WIKI = 'a9b8c7d6-e5f4-4a3b-8c2d-1e0f9a8b7c6d';
const projectWiki = (req: RecordedRequest) => {
  if (req.path === `/graph/project/${P}/default-wiki`) return { type: 'wiki', id: WIKI, project_id: P, name: 'p wiki' };
  // A word no page is named after yet: the answer is "missing", and it is an answer.
  if (req.path === `/graph/wiki/${WIKI}/resolve`) return { kind: 'missing' };
  return undefined;
};

/** The project list (`LazyAsset.Projects`) — the world's one project. Production
 *  loads it at bootstrap; `getProjectByPath` (an Assets file's owning project)
 *  reads it, so a cold row fetches it once and a warm visit hits the cache. */
const projectList = (req: RecordedRequest) =>
  req.method === 'GET' && req.path === '/graph/project'
    ? [{ type: 'project', ...PROJECT_ROW }, { type: 'project', ...Q_ROW }]
    : undefined;

/** The backend's answer for a project with no auto-launch agent. */
const noAgentToLaunch = (req: RecordedRequest) =>
  req.method === 'POST' && req.path === '/api/v1/agents/auto-launch'
    ? { agent_id: null, process_id: null, process_typeid: null, cancelled: [] }
    : undefined;

const show = (log: readonly RecordedRequest[]) => log.map((r) => `${r.method} ${r.path}`);

beforeEach(() => {
  seedWorld();
});

afterEach(() => {
  vi.restoreAllMocks();
  tabManager.resetForTests();
  resetTabContentLifecycleForTests();
  resetAgentAutoLaunchForTests();
});

describe('dock loader matrix — coverage', () => {
  it('has a row for every ViewType (a new view ships with its loader row)', () => {
    const rowed = new Set(ROWS.map((r) => new URL(r.url, 'http://x').pathname.split('/')[2]));
    const missing = Object.values(ViewType).filter((vt) => !rowed.has(vt) && !retired.has(vt));
    expect(missing).toEqual([]);
  });
});

describe.each(ROWS)('dock loader — $name', ({ url }) => {
  it('settles with at most one redirect, and a warm visit asks the backend for nothing', async () => {
    const log = recordRequests([fakeTabStore(), noAgentToLaunch, indexedDocument, projectWiki, projectList]);

    const cold = await runDockLoader(url);
    expect(cold.outcome, `threw instead of settling: ${cold.outcome === 'error' ? String(cold.error) : ''}`).not.toBe(
      'error',
    );

    // I2 — one redirect at most, to a URL that is itself canonical.
    let target = url;
    if (cold.outcome === 'redirect') {
      // I2 — a redirect is decided before anything is written: no tab is minted
      // for a URL the loader is about to leave.
      expect(
        show(log.filter((r) => r.path.endsWith('/graph/tab/new_tab'))),
        `minted a tab for ${url} before redirecting to ${cold.location}`,
      ).toEqual([]);
      target = cold.location;
      const followed = await runDockLoader(target);
      expect(
        followed,
        `redirect target ${target} redirected again (ping-pong or a multi-hop canonicalization)`,
      ).toEqual({ outcome: 'ok' });
    }

    // I4 — the same place again: everything it needs is already known.
    const before = log.length;
    const warm = await runDockLoader(target);
    expect(warm).toEqual({ outcome: 'ok' });
    expect(show(blockingRequests(log.slice(before))), 'a warm visit waited on the backend').toEqual([]);
  });
});

it('rejects malformed tag names and clears the shared tab error on a valid implied tag', async () => {
  recordRequests([fakeTabStore(), projectList]);
  const tags = DockPointer.forTagBrowser();
  await runDockLoader('/dock/tag/browse/wrong..name');
  expect(getDockLoadError(tags)?.kind).toBe('malformed_tag_pointer');
  await runDockLoader('/dock/tag/browse/ingest.gmail');
  expect(getDockLoadError(tags)).toBeNull();
  await runDockLoader('/dock/tag/blocks/wrong..name');
  expect(getDockLoadError(tags)?.kind).toBe('malformed_tag_pointer');
  await runDockLoader('/dock/tag/blocks/data_management.assets');
  expect(getDockLoadError(tags)).toBeNull();
  // What a click on the Tags tab opens: its stored pointer has no page.
  await runDockLoader('/dock/tag/blocks/wrong..name');
  await runDockLoader('/dock/tag');
  expect(getDockLoadError(tags)).toBeNull();
});

it.each(['app/', 'assets/editor/app/typeid/'])('dock loader — /dock/%smicro_app-<a nano-app> is its page', async (at) => {
  recordRequests([fakeTabStore(), noAgentToLaunch, indexedDocument, projectWiki, projectList]);
  const id = '56565656-5656-4656-8656-565656565656';
  new WebApp({ id, name: 'usage', kind: 'application.web.nano', page: '/w/p/usage.html' } as never).markAsExpanded();
  const cold = await runDockLoader(`/dock/${at}micro_app-${id}`);
  expect(cold.outcome === 'redirect' && cold.location).toMatch(/editor\/html\/vfs\/.*\/w\/p\/usage\.html$/);
});

describe('dock loader — an Assets document URL is rebased onto its OWN project (rule 2)', () => {
  it.each([
    [WEBAPP, P],
    [Q_WEBAPP, Q],
  ])('micro_app-%s → /dock/project/%s/…', async (app, owner) => {
    recordRequests([fakeTabStore(), noAgentToLaunch, indexedDocument, projectWiki, projectList]);
    const cold = await runDockLoader(`/dock/assets/editor/app/typeid/micro_app-${app}`);
    expect(cold).toMatchObject({ outcome: 'redirect' });
    expect(cold.outcome === 'redirect' && new URL(cold.location, 'http://x').pathname).toBe(
      `/dock/project/${owner}/editor/app/typeid/micro_app-${app}`,
    );
  });
});
