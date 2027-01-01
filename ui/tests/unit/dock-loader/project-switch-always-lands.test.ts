/**
 * A project switch ALWAYS switches — through the REAL resolver and dispatcher
 * (docs/navigation/dock-loading.md).
 *
 * RCA 2026-10-09 (prod 0.2.200): switching to sales-desk resumed its last tab,
 * the `gtm-pipeline` micro app. A stored tab pointer is identity only
 * (`{"viewType":"app","pointer":"micro_app-…"}`), so the resumed URL named no
 * project; the `app` view has no loader of its own, and `adoptScopeProject` on
 * an unscoped dock keeps whatever project is current. The app opened, the chip
 * stayed on the project the user left. Proven both ways on :9007: adding the
 * target's scope to the same URL switched; removing it did not.
 *
 * Contracts pinned here:
 *   1. a resumed context-neutral tab lands in the project being entered;
 *   2. a dock whose own loader FAILS still lands there — the failure renders
 *      inside the target project, never in the one being left;
 *   3. a guest tab (a chat of the project being left, shown in the entered project's
 *      strip) never carries the switch back. RCA 2026-12-22 (prod 0.2.301): it was
 *      flowpad's last-active tab, so entering flowpad resumed it and the shell loader
 *      redirected to the chat's own project — five clicks, no switch.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('@sdk', async (orig) => ({ ...(await orig<typeof import('@sdk')>()), initSdk: vi.fn(async () => {}) }));

import {
  AgenticProcess,
  ComputeNode,
  ContextEntitiesEnum,
  dataContext,
  Markdown,
  Project,
  Shell,
  tabManager,
  TypeId,
  WebApp,
} from '@sdk';
import { activeDisplayDock } from '@src/navigation/open-active-display';
import { presentDockTab } from '@src/navigation/present-dock-tab';
import { DockPointer } from '@src/navigation/DockPointer';
import { getDockLoadError } from '@src/routes/loaders/dock-load-error-store';
import { dockForProjectEntry } from '@src/tabs/project-entry';
import { resetTabContentLifecycleForTests } from '@src/tabs/tab-content-lifecycle';
import { resetAgentAutoLaunchForTests } from '@src/agents/agent-auto-launch-redirect';
import { ViewType } from '@src/types/ViewType';
import { projectScope } from '@sdk/utils/scope-filter';
import {
  fakeTabStore,
  recordRequests,
  runDockLoader,
  seedBootstrap,
  settleDockLoader,
} from '../../utils/dock-loader-harness';

/** The project being left. */
const LEFT = 'aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa';
/** The project being entered (sales-desk). */
const ENTERED = 'bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb';
const CN = 'cccccccc-cccc-4ccc-8ccc-cccccccccccc';
const MICRO_APP = '9eb756fb-2e56-594f-9ed2-820e5dc552e9';
const GUEST_CHAT = 'ffffffff-ffff-4fff-8fff-ffffffffffff';
const GONE_PLAN = 'dddddddd-dddd-4ddd-8ddd-dddddddddddd';

const projectList = () => [
  { type: 'project', id: LEFT, name: 'left', fs_storage_mount_path: '/w/left' },
  { type: 'project', id: ENTERED, name: 'entered', fs_storage_mount_path: '/w/entered' },
];

beforeEach(async () => {
  seedBootstrap({ default_compute_node: { type: ComputeNode.type, id: CN } });
  new ComputeNode({ id: CN, name: 'local' } as never).markAsExpanded();
  for (const p of projectList()) new Project(p as never).markAsExpanded();
  await dataContext.setContextEntityTypeId(ContextEntitiesEnum.CurrentProjectTypeId, new TypeId(Project.type, LEFT));
});

afterEach(() => {
  vi.restoreAllMocks();
  tabManager.resetForTests();
  resetTabContentLifecycleForTests();
  resetAgentAutoLaunchForTests();
});

/** Resume `pointer` as the entered project's last-active tab, and load where the switch lands. */
async function switchInto(pointer: DockPointer, target: { type: string; id: string }): Promise<DockPointer> {
  const tabs = fakeTabStore();
  tabs.rows.push({
    id: 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee',
    pointer: pointer.toJSON() ?? '',
    target_type: target.type,
    target_id: target.id,
    project_id: ENTERED,
    name: 'resumed',
    visible: true,
    last_active_at: 1791472165903,
    tab_order: 0,
  });
  recordRequests([tabs, (req) => (req.method === 'GET' && req.path === '/graph/project' ? projectList() : undefined)]);
  const dock = await dockForProjectEntry(ENTERED, DockPointer.forProject(LEFT));
  // The resumed tab itself — not the project-landing fallback, which adopts the project on its own.
  expect(dock.viewType).toBe(pointer.viewType);
  const outcome = await runDockLoader(dock.toUrl('/'));
  expect(outcome).toEqual({ outcome: 'ok' });
  return dock;
}

describe('project switch always lands in the entered project', () => {
  it('a resumed micro-app tab (no loader, no entity project) switches the project', async () => {
    await switchInto(new DockPointer(ViewType.APP, `micro_app-${MICRO_APP}`), { type: 'micro_app', id: MICRO_APP });

    expect(dataContext.project?.id).toBe(ENTERED);
  });

  it('a resumed tab whose own loader fails still switches — the error renders in the entered project', async () => {
    const dock = await switchInto(new DockPointer(ViewType.PLAN, `typeid/plan-${GONE_PLAN}`), {
      type: 'plan',
      id: GONE_PLAN,
    });

    expect(getDockLoadError(dock)?.kind).toBe('plan_not_found');
    expect(dataContext.project?.id).toBe(ENTERED);
  });

  it("the entered project's last tab is a chat of the project being left — the switch still lands", async () => {
    new AgenticProcess({ id: GUEST_CHAT, project_id: LEFT, workdir: '/w/left' } as never).markAsExpanded();
    const tabs = fakeTabStore();
    tabs.rows.push({
      id: 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee',
      pointer: DockPointer.forShell(`agentic_process-${GUEST_CHAT}`).presentedInProject(ENTERED).toJSON() ?? '',
      target_type: AgenticProcess.type,
      target_id: GUEST_CHAT,
      project_id: ENTERED,
      name: 'guest chat',
      visible: true,
      last_active_at: 1797933303243,
      tab_order: 0,
    });
    recordRequests([
      tabs,
      (req) => (req.method === 'GET' && req.path === '/graph/project' ? projectList() : undefined),
    ]);

    let url = (await dockForProjectEntry(ENTERED, DockPointer.forProject(LEFT))).toUrl('/');
    let outcome = await runDockLoader(url);
    if (outcome.outcome === 'redirect') {
      url = outcome.location;
      outcome = await runDockLoader(url);
    }

    expect(outcome).toEqual({ outcome: 'ok' });
    expect({ project: dataContext.project?.id, url }).toEqual({
      project: ENTERED,
      url: expect.stringContaining(ENTERED),
    });
  });
});

/**
 * RCA 2026-12-17 (prod 0.2.298): `/dock/app/micro_app-<id>` showed the app with no
 * selected tab. The tab is filed under the app's OWN project, nothing entered it, and
 * the strip lists only the active project's tabs. Proven both ways on :9007.
 */
it("an app's bare URL enters the app's project, so its tab is in the strip on screen", async () => {
  new WebApp({ id: MICRO_APP, name: 'app', project_id: ENTERED } as never).markAsExpanded();
  recordRequests([
    fakeTabStore(),
    (req) => (req.method === 'GET' && req.path === '/graph/project' ? projectList() : undefined),
  ]);

  const outcome = await runDockLoader(new DockPointer(ViewType.APP, `micro_app-${MICRO_APP}`).toUrl('/'));

  expect(outcome).toEqual({ outcome: 'ok' });
  const strip = tabManager.forProject(dataContext.project?.id ?? null);
  expect(strip.map((tab) => tab.target_id)).toContain(MICRO_APP);
});

/**
 * RCA 2026-12-19 (prod 0.2.300): a session of one project showed an app of another (a mock).
 * Opening that session redirected to the app, the loader entered the app's project, and the
 * app's tab — filed by the show under the session's project — was not in the strip on screen.
 */
it("opening a session that showed another project's app lands on a strip holding that app's tab", async () => {
  const SESSION = 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee';
  const host = `agentic_process-${SESSION}`;
  const target = { kind: 'app', typeid: `micro_app-${MICRO_APP}` } as never;
  new WebApp({ id: MICRO_APP, name: 'Mock', project_id: ENTERED } as never).markAsExpanded();
  new AgenticProcess({
    id: SESSION,
    name: 's',
    project_id: LEFT,
    context_data: { last_shown: target },
  } as never).markAsExpanded();
  recordRequests([
    fakeTabStore(),
    (req) => (req.method === 'GET' && req.path === '/graph/project' ? projectList() : undefined),
  ]);
  // The live show belongs to this workspace even though the app belongs to another project.
  await presentDockTab(DockPointer.forVibeSession(SESSION), { projectId: LEFT });
  const parent = tabManager.sessionTab(SESSION)!;
  await presentDockTab(activeDisplayDock(target, { host, projectId: LEFT })!, {
    projectId: LEFT,
    parentTabId: parent.id,
  });

  const { url, outcome } = await settleDockLoader(
    `/dock/vibe/${host}?scope-mode=project&scope-activeProjectId=${LEFT}`,
  );

  expect(outcome).toEqual({ outcome: 'ok' });
  expect(url).toContain(`micro_app-${MICRO_APP}`);
  const strip = tabManager.forProject(dataContext.project?.id ?? null);
  expect(strip.map((tab) => tab.target_id)).toContain(MICRO_APP);
});

/** The same mock as a top-level tab beside the session: its chip opens the app's bare address. */
it("clicking another project's app shown beside a session stays on the strip holding its tab", async () => {
  new WebApp({ id: MICRO_APP, name: 'Mock', project_id: ENTERED } as never).markAsExpanded();
  recordRequests([
    fakeTabStore(),
    (req) => (req.method === 'GET' && req.path === '/graph/project' ? projectList() : undefined),
  ]);
  const app = new DockPointer(ViewType.APP, `micro_app-${MICRO_APP}`);
  await presentDockTab(app, { projectId: LEFT });

  expect(await runDockLoader(app.toUrl('/'))).toEqual({ outcome: 'ok' });

  const strip = tabManager.forProject(dataContext.project?.id ?? null);
  expect(strip.map((tab) => tab.target_id)).toContain(MICRO_APP);
});

/**
 * RCA 2026-12-25 (prod 0.2.302): a session's sub tab showing another project's content moved the
 * whole window to that project when clicked, and the session's own tab left the strip.
 */
describe("a session's sub tab keeps the session's project", () => {
  const SESSION = 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee';
  const TERMINAL = 'ffffffff-ffff-4fff-8fff-ffffffffffff';
  const DOC = '99999999-9999-4999-8999-999999999999';

  it.each([
    ['an app', new DockPointer(ViewType.APP, `micro_app-${MICRO_APP}`)],
    ['a document', new DockPointer(ViewType.ASSETS, `editor/markdown/typeid/markdown-${DOC}`)],
    ['a terminal', DockPointer.forShell(TERMINAL)],
  ])('%s of another project', async (_name, content) => {
    const own = { project_id: ENTERED, name: 'theirs' };
    new WebApp({ id: MICRO_APP, ...own } as never).markAsExpanded();
    new Shell({ id: TERMINAL, ...own } as never).markAsExpanded();
    new Markdown({ id: DOC, ...own } as never).markAsExpanded();
    new AgenticProcess({ id: SESSION, name: 's', project_id: LEFT } as never).markAsExpanded();
    recordRequests([
      fakeTabStore(),
      (req) => (req.method === 'GET' && req.path === '/graph/project' ? projectList() : undefined),
    ]);
    await presentDockTab(DockPointer.forVibeSession(SESSION), { projectId: LEFT });

    const url = content.nestedInVibe(`agentic_process-${SESSION}`).toUrl('/');
    expect(await runDockLoader(url)).toEqual({ outcome: 'ok' });

    expect(dataContext.project?.id).toBe(LEFT);
  });
});

/**
 * RCA 2026-12-25 (prod 0.2.302+local7): a session of another project, put in this strip by
 * `flow show`. Its chip redirected to the session's own project, whose strip does not hold the
 * tab: the window changed project and no tab was selected.
 */
describe("another project's content shown in this strip", () => {
  const SESSION = 'eeeeeeee-eeee-4eee-8eee-eeeeeeeeeeee';
  const dock = DockPointer.forShell(`agentic_process-${SESSION}`);

  /** Load `url` with `shown` open as a guest tab here. Answers the pointers the load asked to save. */
  async function open(url: DockPointer, shown = dock.presentedInProject(LEFT)) {
    const tabs = fakeTabStore();
    tabs.rows.push({
      id: '77777777-7777-4777-8777-777777777777',
      pointer: shown.toJSON() ?? '',
      target_type: shown.targetTypeId!.type,
      target_id: shown.targetTypeId!.id,
      project_id: LEFT,
      target_project_id: ENTERED,
      name: 's',
      visible: true,
      last_active_at: 1,
      tab_order: 0,
    });
    new AgenticProcess({ id: SESSION, name: 's', project_id: ENTERED } as never).markAsExpanded();
    const log = recordRequests([
      tabs,
      (req) => (req.method === 'GET' && req.path === '/graph/project' ? projectList() : undefined),
    ]);
    expect((await settleDockLoader(url.toUrl('/'))).outcome).toEqual({ outcome: 'ok' });
    return log.filter((r) => r.path.endsWith('/new_tab')).map((r) => JSON.parse((r.body as { pointer: string }).pointer));
  }

  it.each([
    ['its chip', dock.withScopeFilter(projectScope(LEFT))],
    ['its bare address', dock],
  ])("a session's %s stays on the strip holding its tab", async (_name, url) => {
    expect(await open(url)).toEqual([]);
    expect(dataContext.project?.id).toBe(LEFT);
  });

  it('"Open in <project>" enters its own project and takes the tab along', async () => {
    const [moved] = await open(dock.inOwnProject(ENTERED));
    expect(moved).toMatchObject({ pointer: dock.pointer, presentedIn: ENTERED });
    expect(dataContext.project?.id).toBe(ENTERED);
  });

  it("a dependency's app stays its consumer's: naming the provider saves nothing", async () => {
    const app = new DockPointer(ViewType.APP, `micro_app-${MICRO_APP}`, {
      providerProject: ENTERED,
      consumerProject: LEFT,
    });
    expect(await open(app.inOwnProject(ENTERED), app)).toEqual([]);
  });
});
