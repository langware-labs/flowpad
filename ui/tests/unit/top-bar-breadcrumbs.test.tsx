/**
 * The address bar's crumb resolution.
 *
 * Two contracts carry the weight here:
 *   1. the bar paints something useful on the FIRST frame — it must never block
 *      on the network to say where you are;
 *   2. a navigation mid-resolution can never let the previous page's ancestors
 *      land in the new page's address.
 */
import { renderHook, waitFor } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';

const ctx = vi.hoisted(() => ({
  project: { displayName: 'Acme', id: 'p1' } as unknown,
  activeEntity: null as unknown,
  activeEntityTypeId: null as unknown,
  localUser: null as unknown,
}));
vi.mock('@src/hooks/useContext', () => ({ useContext: () => ctx }));
const shown = vi.hoisted(() => new Map<string, string>());
const own = vi.hoisted(() => new Map<string, { icon: string }>());
vi.mock('@src/hooks/use-nano-app', () => ({ useNanoApp: () => null }));
vi.mock('@src/hooks/use-shown-types', () => ({
  iconColorFieldOf: () => null,
  useShownType:
    () =>
    (type: string, { id }: { id: string }) =>
      shown.get(id) ?? type,
  useOwnIcon:
    () =>
    ({ id }: { id: string }) =>
      own.get(id) ?? null,
}));
import { dataManager, Tab, tabManager, TypeId } from '@sdk';
import { canonicalWikiWord } from '@src/navigation/asset-doc-pointer-grammar';
import * as ancestors from '@src/navigation/entity-ancestors';
import * as subjectEditor from '@src/navigation/subject-editor';
import { DockPointer } from '@src/navigation/DockPointer';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { lucideByName } from '@src/lib/lucide-by-name';
import { useEntityBreadcrumbs } from '@src/components/top-nav-bar/use-entity-breadcrumbs';
import { resetWikiResolveResultsForTests, setWikiResolveResult } from '@src/routes/loaders/wiki-resolve-store';

const DOC = new TypeId('markdown', '11111111-1111-4111-8111-111111111111');
const PROJECT_ID = '44444444-4444-4444-8444-444444444444';
const OTHER_PROJECT_ID = '55555555-5555-4555-8555-555555555555';
const FOLDER = new TypeId('markdown', '22222222-2222-4222-8222-222222222222');

/**
 * Minimal DockPointer stand-in.
 *
 * `pointer` is what identifies the addressed content — deliberately NOT
 * `tabHash`, which identifies the TAB and is shared by everything opened inside
 * it (every document in the assets tab has the hash `assets|project:<id>`).
 */
function dock(pointer: string, targetTypeId: TypeId | null = DOC) {
  return { pointer, tabHash: 'tab-1', targetTypeId, viewType: 'editor', options: {} } as never;
}

/** A promise we resolve by hand, to hold Phase 1 open. */
function deferred<T>() {
  let resolve!: (v: T) => void;
  const promise = new Promise<T>((r) => (resolve = r));
  return { promise, resolve };
}

beforeEach(() => {
  tabManager.adoptGlobal([]);
  ctx.project = { displayName: 'Acme', id: 'p1' };
  ctx.activeEntity = null;
  ctx.activeEntityTypeId = null;
  ctx.localUser = null;
});
afterEach(() => vi.restoreAllMocks());

describe('useEntityBreadcrumbs', () => {
  it('paints project and current entity before any fetch resolves', () => {
    const gate = deferred<any>();
    vi.spyOn(Tab, 'resolveDockTarget').mockReturnValue(gate.promise);

    const { result } = renderHook(() => useEntityBreadcrumbs(dock('a')));

    // Synchronous — nothing has been awaited yet.
    expect(result.current.crumbs.map((c) => c.kind)).toEqual(['project', 'current']);
    expect(result.current.crumbs[0].label).toBe('Acme');
    expect(result.current.targetTypeId?.toString()).toBe(DOC.toString());
  });

  it('draws a document with statements with the icon of what it is shown as', () => {
    vi.spyOn(Tab, 'resolveDockTarget').mockReturnValue(deferred<any>().promise);
    vi.spyOn(dataManager, 'iconForType').mockImplementation((type) => (type === 'statement_doc' ? 'Sigma' : 'File'));
    shown.set(DOC.id, 'statement_doc');

    const { result } = renderHook(() => useEntityBreadcrumbs(dock('a')));
    shown.clear();

    expect(iconForType('statement_doc')).not.toBe(iconForType('markdown'));
    expect(result.current.crumbs.at(-1)?.Icon).toBe(iconForType('statement_doc'));
  });

  it('fills the middle in once the ancestors resolve', async () => {
    vi.spyOn(Tab, 'resolveDockTarget').mockResolvedValue({
      targetTypeId: DOC,
      target: { displayName: 'Design notes', parent_type_id: FOLDER.toString() },
      projectId: 'p1',
    } as never);
    vi.spyOn(ancestors, 'resolveAncestorChain').mockResolvedValue([
      { typeId: FOLDER, entity: { displayName: 'Research' } as never },
    ]);

    const { result } = renderHook(() => useEntityBreadcrumbs(dock('a')));

    await waitFor(() => expect(result.current.crumbs).toHaveLength(3));
    expect(result.current.crumbs.map((c) => c.label)).toEqual(['Acme', 'Research', 'Design notes']);
    expect(result.current.crumbs.map((c) => c.kind)).toEqual(['project', 'ancestor', 'current']);
  });

  it('the subject crumb opens the subject in its own editor — a dead crumb only inside that editor', async () => {
    const EDITOR = new TypeId('micro_app', '99999999-9999-4999-8999-999999999999');
    const BROWSER = new TypeId('micro_app', '77777777-7777-4777-8777-777777777777');
    const DATASET = 'dataset-88888888-8888-4888-8888-888888888888';
    vi.spyOn(subjectEditor, 'subjectEditorPointer').mockResolvedValue(DockPointer.forAppEntity(EDITOR, { subject: DATASET }));
    vi.spyOn(ancestors, 'resolveAncestorChain').mockResolvedValue([]);
    vi.spyOn(dataManager, 'getByTypeId').mockResolvedValue({ displayName: 'SmartNavigator' } as never);
    const openOn = (app: TypeId) => {
      vi.spyOn(Tab, 'resolveDockTarget').mockResolvedValue({ targetTypeId: app, target: { title: 'an app' }, projectId: null } as never);
      return { pointer: app.toString(), tabHash: 'tab-1', targetTypeId: app, viewType: 'app', options: { subject: DATASET } } as never;
    };

    own.set(new TypeId(DATASET).id, { icon: 'Rocket' });
    const fromBrowser = renderHook(() => useEntityBreadcrumbs(openOn(BROWSER)));
    await waitFor(() => expect(fromBrowser.result.current.crumbs[1].pointer?.toUrl()).toContain(EDITOR.toString()));

    // Its own icon, and a click on it changes the dataset's, not the app's.
    expect(fromBrowser.result.current.crumbs[1].Icon).toBe(lucideByName('Rocket'));
    expect(fromBrowser.result.current.crumbs[1].iconFor?.toString()).toBe(DATASET);
    own.clear();

    const fromEditor = renderHook(() => useEntityBreadcrumbs(openOn(EDITOR)));
    await waitFor(() => expect(fromEditor.result.current.crumbs[1].label).toBe('SmartNavigator'));
    expect(fromEditor.result.current.crumbs[1].pointer).toBeNull();
  });

  it('never lets a stale resolution reach a newer address', async () => {
    const first = deferred<any>();
    const resolveDockTarget = vi.spyOn(Tab, 'resolveDockTarget').mockReturnValueOnce(first.promise);
    const chain = vi.spyOn(ancestors, 'resolveAncestorChain');

    const { result, rerender } = renderHook(({ d }) => useEntityBreadcrumbs(d), {
      initialProps: { d: dock('a') },
    });

    // Navigate away — same TAB, different document, which is exactly the case
    // that used to leave the address stuck on the previous page. THEN let the
    // first dock's resolution land.
    resolveDockTarget.mockResolvedValue({ targetTypeId: DOC, target: null, projectId: null } as never);
    chain.mockResolvedValue([]);
    rerender({ d: dock('b') });
    first.resolve({
      targetTypeId: FOLDER,
      target: { displayName: 'STALE', parent_type_id: null },
      projectId: 'p1',
    });

    await waitFor(() => expect(result.current.crumbs).toHaveLength(2));
    expect(result.current.crumbs.some((c) => c.label === 'STALE')).toBe(false);
  });

  it('addresses a file shown in a session display as project › process › file', async () => {
    const PROCESS_ID = '66666666-6666-4666-8666-666666666666';
    vi.spyOn(Tab, 'resolveDockTarget').mockReturnValue(deferred<any>().promise);
    vi.spyOn(dataManager, 'getByTypeId').mockImplementation(async (typeId: any) =>
      String(typeId) === `agentic_process-${PROCESS_ID}` ? ({ displayName: 'Neti session' } as never) : (null as never),
    );
    const hosted = {
      pointer: 'vfs/compute_node-@local/course/index.html',
      tabHash: 'tab-1',
      targetTypeId: null,
      viewType: 'editor',
      options: {},
      hostProcessId: `agentic_process-${PROCESS_ID}`,
      resourceVfsPath: { filename: 'index.html', machinePath: '/course/index.html' },
    } as never;

    const { result } = renderHook(() => useEntityBreadcrumbs(hosted));

    // The process segment is there on the first frame, before its name loads.
    expect(result.current.crumbs.map((c) => c.kind)).toEqual(['project', 'ancestor', 'current']);
    await waitFor(() => expect(result.current.crumbs[1].label).toBe('Neti session'));
    expect(result.current.crumbs[1].pointer?.toUrl()).toContain(`agentic_process-${PROCESS_ID}`);
    expect(result.current.crumbs[2].label).toBe('index.html');
  });

  it('a session, then a file in its display: the session is never named twice, not for one frame', async () => {
    const SESSION = new TypeId('agentic_process', '66666666-6666-4666-8666-666666666666');
    const resolve = vi.spyOn(Tab, 'resolveDockTarget').mockImplementation((d) =>
      Promise.resolve({
        targetTypeId: (d as { targetTypeId: TypeId | null }).targetTypeId,
        target: null,
        projectId: null,
      } as never),
    );
    vi.spyOn(dataManager, 'getByTypeId').mockResolvedValue(null as never);
    vi.spyOn(ancestors, 'resolveAncestorChain').mockResolvedValue([]);
    const session = { pointer: SESSION.toString(), tabHash: 'tab-1', targetTypeId: SESSION, viewType: 'vibe', options: {} };
    const hosted = {
      pointer: 'vfs/compute_node-@local/course/index.html',
      tabHash: 'tab-1',
      targetTypeId: null,
      viewType: 'editor',
      options: {},
      hostProcessId: SESSION.toString(),
      resourceVfsPath: { filename: 'index.html', machinePath: '/course/index.html' },
    };
    const frames: string[][] = [];
    const { rerender } = renderHook(
      ({ dock }) => {
        const { crumbs } = useEntityBreadcrumbs(dock as never);
        frames.push(crumbs.map((c) => c.key));
        return crumbs;
      },
      { initialProps: { dock: session as unknown } },
    );
    // The session's own address has resolved the session as its target.
    await waitFor(() => expect(resolve).toHaveBeenCalledTimes(1));
    await Promise.resolve();

    rerender({ dock: hosted });
    await waitFor(() => expect(resolve).toHaveBeenCalledTimes(2));

    for (const keys of frames) expect(new Set(keys).size, keys.join(' › ')).toBe(keys.length);
  });

  it('addresses a live session as conversation › live session', async () => {
    const SESSION = new TypeId('remote_worker_session', '99999999-9999-4999-8999-999999999999');
    const CONV_ID = 'aaaaaaaa-0000-4000-8000-00000000000a';
    ctx.project = null; // a person-to-person chat has no project
    vi.spyOn(Tab, 'resolveDockTarget').mockResolvedValue({
      targetTypeId: SESSION,
      target: { displayName: 'Live session · Carol', conversation_id: CONV_ID },
      projectId: null,
    } as never);
    vi.spyOn(ancestors, 'resolveAncestorChain').mockResolvedValue([]);
    vi.spyOn(dataManager, 'getByTypeId').mockImplementation(async (typeId: any) =>
      String(typeId) === `conversation-${CONV_ID}` ? ({ displayName: 'Carol Lane, Alice' } as never) : (null as never),
    );

    const { result } = renderHook(() =>
      useEntityBreadcrumbs({ ...dock('live', SESSION), viewType: 'live_session' } as never),
    );

    await waitFor(() => expect(result.current.crumbs.map((c) => c.label)).toContain('Carol Lane, Alice'));
    const labels = result.current.crumbs.map((c) => c.label);
    expect(labels.indexOf('Carol Lane, Alice')).toBeLessThan(labels.length - 1); // before the session
    const conv = result.current.crumbs.find((c) => c.label === 'Carol Lane, Alice')!;
    expect(conv.kind).toBe('ancestor');
    expect(conv.pointer?.toUrl()).toContain(`conversation/${CONV_ID}`);
  });

  it('addresses an app opened on a subject as project › subject › app', async () => {
    const APP = new TypeId('micro_app', '77777777-7777-4777-8777-777777777777');
    const DATASET = 'dataset-88888888-8888-4888-8888-888888888888';
    vi.spyOn(Tab, 'resolveDockTarget').mockResolvedValue({
      targetTypeId: APP,
      target: { displayName: 'dataset-editor', title: 'Dataset editor', parent_type_id: null },
      projectId: null,
    } as never);
    vi.spyOn(ancestors, 'resolveAncestorChain').mockResolvedValue([]);
    vi.spyOn(dataManager, 'getByTypeId').mockImplementation(async (typeId: any) =>
      String(typeId) === DATASET ? ({ displayName: 'SmartNavigationLog' } as never) : (null as never),
    );
    const onSubject = {
      pointer: APP.toString(),
      tabHash: 'tab-1',
      targetTypeId: APP,
      viewType: 'app',
      options: { subject: DATASET },
    } as never;

    const { result } = renderHook(() => useEntityBreadcrumbs(onSubject));

    await waitFor(() =>
      expect(result.current.crumbs.map((c) => c.label)).toEqual(['Acme', 'SmartNavigationLog', 'Dataset editor']),
    );
    expect(result.current.crumbs.map((c) => c.kind)).toEqual(['project', 'ancestor', 'current']);
  });

  it('uses the context entity for an instant label when it is the same thing', () => {
    ctx.activeEntityTypeId = DOC;
    ctx.activeEntity = { displayName: 'Design notes' };
    vi.spyOn(Tab, 'resolveDockTarget').mockReturnValue(deferred<any>().promise);

    const { result } = renderHook(() => useEntityBreadcrumbs(dock('a')));

    expect(result.current.crumbs[1].label).toBe('Design notes');
  });

  it('names a target-less dock without leaving the address empty', () => {
    vi.spyOn(Tab, 'resolveDockTarget').mockResolvedValue({
      targetTypeId: null,
      target: null,
      projectId: null,
    } as never);

    const { result } = renderHook(() => useEntityBreadcrumbs(dock('a', null)));

    expect(result.current.crumbs).toHaveLength(2);
    expect(result.current.crumbs[1].label).toBeTruthy();
    expect(result.current.crumbs[1].pointer).toBeNull();
  });

  it('names the Tags tab by the browser on show, with its icon', () => {
    vi.spyOn(Tab, 'resolveDockTarget').mockReturnValue(deferred<any>().promise);
    const last = (at: DockPointer) => renderHook(() => useEntityBreadcrumbs(at)).result.current.crumbs.at(-1)!;
    const tags = last(DockPointer.forTagBrowser('data.assets'));
    const blocks = last(DockPointer.forBlockBrowser('data.assets'));
    expect([tags.label, blocks.label]).toEqual(['Tags', 'Statements']);
    expect(blocks.Icon).toBe(lucideByName('flowpad.statements'));
    expect(tags.Icon).not.toBe(blocks.Icon);
  });

  it.each([
    [undefined, 'Token sources'],
    ['My funding settings', 'My funding settings'],
  ])('uses the registered view title while preserving explicit tab name %s', (tabName, expected) => {
    vi.spyOn(Tab, 'resolveDockTarget').mockReturnValue(deferred<any>().promise);
    vi.spyOn(tabManager, 'findByDockKey').mockReturnValue(tabName ? ({ name: tabName } as never) : undefined);
    const sourceDock = {
      pointer: 'llm-sources',
      tabHash: 'llm-sources',
      targetTypeId: null,
      viewType: 'llm-sources',
      options: {},
    } as never;

    const { result } = renderHook(() => useEntityBreadcrumbs(sourceDock));

    expect(result.current.crumbs[1].label).toBe(expected);
  });

  it('addresses the organization graph as Organization > Graph, and gets you back', async () => {
    // The graph is a LENS on People & teams, not a separate place. Addressing it
    // as "Worldview" named the widget instead of the subject and made it a dead
    // end — the only way out was the back button.
    vi.spyOn(Tab, 'resolveDockTarget').mockResolvedValue({
      targetTypeId: null,
      target: null,
      projectId: null,
    } as never);
    ctx.project = null;

    const orgGraph = {
      pointer: 'organization',
      tabHash: 'hub|worldview|organization',
      targetTypeId: null,
      viewType: 'worldview',
      options: {},
    } as never;

    const { result } = renderHook(() => useEntityBreadcrumbs(orgGraph));

    await waitFor(() => expect(result.current.crumbs).toHaveLength(2));
    const [organization, current] = result.current.crumbs;

    expect(organization.label).toBe('Organization');
    // Navigable: this is the whole point — clicking it returns to the screen.
    expect(organization.pointer).not.toBeNull();
    expect(organization.pointer?.viewType).toBe('organization');

    expect(current.label).toBe('Graph');
    expect(current.pointer).toBeNull();
  });

  it("says Home on the project's own page rather than the name twice", async () => {
    ctx.project = { displayName: 'Acme', id: PROJECT_ID };
    const projectTypeId = new TypeId('project', PROJECT_ID);
    vi.spyOn(Tab, 'resolveDockTarget').mockResolvedValue({
      targetTypeId: projectTypeId,
      target: { displayName: 'Acme', parent_type_id: null },
      projectId: PROJECT_ID,
    } as never);

    const { result } = renderHook(() => useEntityBreadcrumbs(dock('p', projectTypeId)));

    await waitFor(() => expect(result.current.crumbs[1].label).toBe('Home'));
    expect(result.current.crumbs.map((c) => c.label)).toEqual(['Acme', 'Home']);
  });

  it('still names a DIFFERENT project normally', async () => {
    // Only the active project collapses to "Home" — another project's page is
    // a real destination and keeps its name.
    ctx.project = { displayName: 'Acme', id: PROJECT_ID };
    const otherProject = new TypeId('project', OTHER_PROJECT_ID);
    vi.spyOn(Tab, 'resolveDockTarget').mockResolvedValue({
      targetTypeId: otherProject,
      target: { displayName: 'Other', parent_type_id: null },
      projectId: OTHER_PROJECT_ID,
    } as never);

    const { result } = renderHook(() => useEntityBreadcrumbs(dock('p2', otherProject)));

    await waitFor(() => expect(result.current.crumbs[1].label).toBe('Other'));
  });

  it('drops the project crumb when there is no project (hub)', () => {
    ctx.project = null;
    vi.spyOn(Tab, 'resolveDockTarget').mockReturnValue(deferred<any>().promise);

    const { result } = renderHook(() => useEntityBreadcrumbs(dock('a')));

    expect(result.current.crumbs.map((c) => c.kind)).toEqual(['current']);
  });

  it('prefers the type label over a fabricated display name', async () => {
    // `displayName` falls back to `<type>-<idtail>` for a nameless entity.
    // "Markdown" reads better in an address bar than "markdown-1111…".
    vi.spyOn(Tab, 'resolveDockTarget').mockResolvedValue({
      targetTypeId: DOC,
      target: { displayName: 'markdown-11111111', hasSyntheticDisplayName: true, parent_type_id: null },
      projectId: 'p1',
    } as never);

    const { result } = renderHook(() => useEntityBreadcrumbs(dock('a')));

    await waitFor(() => expect(result.current.crumbs[1].label).not.toBe('markdown-11111111'));
    expect(result.current.crumbs[1].label).toBeTruthy();
  });

  it('still shows an address when the dock cannot be resolved at all', async () => {
    vi.spyOn(Tab, 'resolveDockTarget').mockRejectedValue(new Error('offline'));

    const { result } = renderHook(() => useEntityBreadcrumbs(dock('a')));

    // Phase 0's crumbs stand on their own — the rejection must not blank the bar.
    await waitFor(() => expect(result.current.crumbs.map((c) => c.kind)).toEqual(['project', 'current']));
  });
});

/**
 * A wiki route is the one asset form addressed by WORD rather than by typeid or
 * path — deliberately, so it survives a rename. That means `targetTypeId` and
 * `vfsPath` are both empty, and the bar used to fall through to the generic
 * view crumb: "Assets" with a grid glyph, on a page that plainly knows it is a
 * wiki page. It reads `Project / <Wiki> / <word>` instead.
 */
describe('useEntityBreadcrumbs — wiki routes', () => {
  const WIKI_ID = '66666666-6666-4666-8666-666666666666';
  const PAGE = new TypeId('markdown', '77777777-7777-4777-8777-777777777777');

  /** An assets dock whose pointer is `wiki/<space>/<word>`, with the `wikiRef`
   *  getter the real DockPointer exposes. */
  function wikiDock(space: string, name: string) {
    return {
      pointer: `wiki/${space}/${name}`,
      tabHash: 'tab-1',
      targetTypeId: null,
      viewType: 'assets',
      options: {},
      wikiRef: { space, name, word: canonicalWikiWord(name) },
    } as never;
  }

  beforeEach(() => {
    resetWikiResolveResultsForTests();
    // A wiki dock carries no typeid and no vfs path, so this is what the real
    // resolver answers.
    vi.spyOn(Tab, 'resolveDockTarget').mockResolvedValue({
      targetTypeId: null,
      target: null,
      projectId: null,
    } as never);
  });
  afterEach(() => resetWikiResolveResultsForTests());

  it('names the page from the word on the first frame, with no fetch', () => {
    vi.spyOn(dataManager, 'getByTypeId').mockReturnValue(deferred<any>().promise as never);

    const { result } = renderHook(() => useEntityBreadcrumbs(wikiDock(WIKI_ID, 'Duplicate assets')));

    // Not "Assets" — the word is right there in the URL.
    expect(result.current.crumbs.at(-1)?.label).toBe('Duplicate assets');
    expect(result.current.targetTitle).toBe('Duplicate assets');
  });

  it('labels the page with the word that RESOLVED, not the raw URL segment', async () => {
    vi.spyOn(dataManager, 'getByTypeId').mockResolvedValue({
      displayName: 'Engineering',
      typeId: new TypeId('wiki', WIKI_ID),
    } as never);

    // The backend canonicalizes `Docs/Nested Child Page` to `Docs` and serves
    // that page; echoing the URL segment would name a page nobody opened.
    const { result } = renderHook(() => useEntityBreadcrumbs(wikiDock(WIKI_ID, 'Docs/Nested Child Page')));

    await waitFor(() => expect(result.current.crumbs.at(-1)?.label).toBe('Docs'));
    expect(result.current.targetTitle).toBe('Docs');
  });

  it('puts the Wiki between the project and the page', async () => {
    vi.spyOn(dataManager, 'getByTypeId').mockResolvedValue({
      displayName: 'Engineering',
      typeId: new TypeId('wiki', WIKI_ID),
    } as never);

    const { result } = renderHook(() => useEntityBreadcrumbs(wikiDock(WIKI_ID, 'Duplicate assets')));

    await waitFor(() => expect(result.current.crumbs.map((c) => c.kind)).toEqual(['project', 'ancestor', 'current']));
    expect(result.current.crumbs.map((c) => c.label)).toEqual(['Acme', 'Engineering', 'Duplicate assets']);
  });

  it('adopts the resolved page as the target once the route resolves the word', async () => {
    vi.spyOn(dataManager, 'getByTypeId').mockResolvedValue(null as never);
    setWikiResolveResult(WIKI_ID, 'Duplicate assets', { kind: 'resolved', target_typeid: PAGE, source: 'entry' });

    const { result } = renderHook(() => useEntityBreadcrumbs(wikiDock(WIKI_ID, 'Duplicate assets')));

    // The target is what the actions cluster bookmarks and shares, so a wiki
    // page has to surface one — but the address still says the word.
    await waitFor(() => expect(result.current.targetTypeId?.toString()).toBe(PAGE.toString()));
    expect(result.current.crumbs.at(-1)?.label).toBe('Duplicate assets');
  });

  it('resolves the @local alias through the active project, not as an id', async () => {
    const byTypeId = vi.spyOn(dataManager, 'getByTypeId').mockResolvedValue(null as never);
    const getDefaultWiki = vi.fn().mockResolvedValue({
      displayName: 'Project Wiki',
      typeId: new TypeId('wiki', WIKI_ID),
    });
    ctx.project = { displayName: 'Acme', id: 'p1', getDefaultWiki };

    const { result } = renderHook(() => useEntityBreadcrumbs(wikiDock('@local', 'Runtime environments')));

    await waitFor(() =>
      expect(result.current.crumbs.map((c) => c.label)).toEqual(['Acme', 'Project Wiki', 'Runtime environments']),
    );
    // `@local` is an alias, never a wiki id — looking it up as one would 404.
    expect(byTypeId).not.toHaveBeenCalled();
    expect(getDefaultWiki).toHaveBeenCalled();
  });
});

/**
 * A project-REBASED asset route (`/dock/project/<id>/<assetSubPointer>`) wears
 * `viewType: 'project'` while addressing an asset. Treating the bare viewType as
 * "the project page" labelled every one of them "Home".
 */
describe('useEntityBreadcrumbs — project-rebased routes are not the project page', () => {
  function projectDock(pointer: string, isProjectShell: boolean, targetTypeId: TypeId | null) {
    return { pointer, tabHash: 'tab-1', targetTypeId, viewType: 'project', options: {}, isProjectShell } as never;
  }

  it('names the asset, not "Home", on a rebased editor route', async () => {
    vi.spyOn(Tab, 'resolveDockTarget').mockResolvedValue({
      targetTypeId: DOC,
      target: { displayName: 'Design notes', parent_type_id: null },
      projectId: 'p1',
    } as never);

    const { result } = renderHook(() =>
      useEntityBreadcrumbs(projectDock(`${PROJECT_ID}/editor/markdown/typeid/${DOC.toString()}`, false, DOC)),
    );

    await waitFor(() => expect(result.current.crumbs.at(-1)?.label).toBe('Design notes'));
  });

  it('still says "Home" on the bare project route', () => {
    vi.spyOn(Tab, 'resolveDockTarget').mockReturnValue(deferred<any>().promise);

    const { result } = renderHook(() => useEntityBreadcrumbs(projectDock(PROJECT_ID, true, null)));

    // The project IS the leading crumb; repeating it would read "Acme › Acme".
    expect(result.current.crumbs.at(-1)?.label).toBe('Home');
  });
});

describe('useEntityBreadcrumbs — whose place this is', () => {
  const nothing = { targetTypeId: null, target: null, projectId: null } as never;

  it("reads the user's Stream Inbox as theirs, never a project's", () => {
    vi.spyOn(Tab, 'resolveDockTarget').mockResolvedValue(nothing);
    ctx.localUser = { id: 'u1', name: 'Alice' };
    const streamInbox = {
      pointer: '',
      tabHash: 'stream_inbox',
      targetTypeId: null,
      viewType: 'stream_inbox',
      options: {},
    } as never;

    const { result } = renderHook(() => useEntityBreadcrumbs(streamInbox));

    expect(result.current.crumbs.map((c) => [c.label, c.kind])).toEqual([
      ['Alice', 'ancestor'],
      ['Stream Inbox', 'current'],
    ]);
  });

  it("reads a source's page as Data sources › <source> — this machine's, no project", async () => {
    vi.spyOn(Tab, 'resolveDockTarget').mockResolvedValue(nothing);
    const id = '5b112f8f-06d9-46ff-9ff0-d09748a4d512';
    vi.spyOn(dataManager, 'getByTypeId').mockImplementation(async (typeId: any) =>
      String(typeId) === `data_source-${id}`
        ? ({ id, name: 'Flow Telegram agent', asset_ref: '/x/agentic-assets/data_source/flow-telegram' } as never)
        : (null as never),
    );
    const page = {
      pointer: id,
      tabHash: 'data-sources',
      targetTypeId: null,
      viewType: 'data-sources',
      options: {},
    } as never;

    const { result } = renderHook(() => useEntityBreadcrumbs(page));

    await waitFor(() => expect(result.current.crumbs[1]?.label).toBe('Flow Telegram agent'));
    const [list, source] = result.current.crumbs;
    expect(result.current.crumbs).toHaveLength(2);
    expect(list.pointer?.viewType).toBe('data-sources');
    expect(source.kind).toBe('current');
  });
});
