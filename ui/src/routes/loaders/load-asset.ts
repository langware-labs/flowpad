/**
 * Asset dock loader for
 *   /dock/assets/editor/<editor>/<method>/<value>
 *   /dock/assets/wiki/<space>/<name>
 *   /dock/assets/list/<typeName>            (browser view — no-op here)
 *   /dock/assets/folder/<typeName>/<id>/... (browser view — no-op here)
 *   /dock/assets/project-home               (browser view — no-op here)
 *
 * URL-first asset resolution: parse the pointer, resolve the backing entity by
 * its routing method, and write it into context (warm the cache + set the active
 * entity) so the editor renders without doing its own path resolution. No
 * redirect — every routing method (`vfs`, `typeid`, `wiki`) is a first-class
 * resting URL. Best-effort: a miss/parse-failure is non-fatal (the view renders
 * its own missing/error state); never throws into the parent dock loader.
 */
import { ContextEntitiesEnum, EventBus, Project, TypeId, VFSPath, WebApp, dataContext, dataManager } from '@sdk';
import { AssetDocPointer } from '@src/navigation/AssetDocPointer';
import { DockPointer, STATE_KEY_PARAM } from '@src/navigation/DockPointer';
import { AssetMode, AssetRoutingMethod, isBrowseListPointer, isFileOnlyEditor } from '@src/navigation/asset-doc-types';
import { resolveWikiWord } from '@src/components/wiki/resolve-wiki';
import type { WikiAuthority } from '@src/components/wiki/resolve-wiki';
import { getWikiResolveResult, setWikiResolveResult } from './wiki-resolve-store';

// The fields the loader derives context from. `project_id` is a backend
// projection, not a typed field on the base entity, so resolved entities are
// narrowed to this shape rather than carried as their full type.
type ContextEntity = {
  typeId: TypeId;
  project_id?: string;
  asset_ref?: string;
  git_origin?: { kind?: string; repo?: string } | null;
};

/** True when `path` is `mount` or lives inside it (path-segment safe). */
function mountContains(mount: string, path: string): boolean {
  const m = mount.replace(/\/+$/, '');
  return path === m || path.startsWith(`${m}/`);
}

/**
 * Mark a resolved entity active AND load its owning project into context, so the
 * editor renders inside the right project (the loader is the single writer of
 * context — derive project from the entity, never optimistically elsewhere).
 * Project is best-effort: an entity without `project_id` (user/system-scoped)
 * leaves the current project untouched.
 *
 * Current-project priority: when the asset's path lives inside the CURRENT
 * project's mount, opening it must NOT switch the active project — even if the
 * entity's stamped `project_id` names a different (e.g. nested or umbrella)
 * project. The switch is for crossing into a genuinely different project, not
 * for re-deriving ownership of a file the user is already working on.
 *
 * `keepProject`: the URL names a project — the user's decision, final. The
 * entity opens as a guest of that project and never switches it.
 */
async function setEntityContext(entity: ContextEntity | null, keepProject = false): Promise<void> {
  if (!entity) return;
  await dataContext.setActiveEntityTypeId(entity.typeId);
  if (keepProject) return;
  // On the hub an asset row has no `project_id`: the hosted repo it lives in names its project.
  const projectId = entity.project_id || (await hubRepoProjectId(entity));
  if (!projectId || projectId === dataContext.project?.id) return;
  const currentMount = dataContext.project?.fs_storage_mount_path;
  if (currentMount && entity.asset_ref && mountContains(currentMount, entity.asset_ref)) return;
  await dataContext.setContextEntityTypeId(
    ContextEntitiesEnum.CurrentProjectTypeId,
    new TypeId(Project.type, projectId),
  );
}

async function hubRepoProjectId(entity: ContextEntity): Promise<string | null> {
  const origin = entity.git_origin;
  if (!!dataContext.caps.localFiles || origin?.kind !== 'hub_repo' || !origin.repo) return null;
  try {
    return (await Project.forHostedRepo(origin.repo))?.id ?? null;
  } catch {
    return null; // best-effort, like the rest of the project choice
  }
}

/** Machine paths `/assets/entity` answered with nothing, this session. */
const pathMisses = new Set<string>();
// A miss holds until an asset entity is created. Every create is announced on the app bus
// whether or not this page keeps the row, so the announcement is what ends the memo.
EventBus.on('app.entity.created', (event) => {
  if ((event.data?.entity as { asset_ref?: unknown } | null | undefined)?.asset_ref) pathMisses.clear();
});
/** Machine paths `/assets/entity` answered with an entity — the URL's own spelling of the path, which
 *  need not match the entity's `asset_ref` (a symlinked dir: `/var/…` in the URL, `/private/var/…` stored). */
const pathHits = new Map<string, TypeId>();

/**
 * The entity at a machine path, cache-first (dock-loading I4): a revisit must not
 * wait on a lookup it already made. A remembered miss (a file nothing indexed)
 * stays a miss until an asset entity is created, so the negative memo heals
 * itself; the view resolves a miss on its own either way.
 */
async function entityAtPath(machine: string): Promise<ContextEntity | null> {
  const known = pathHits.get(machine);
  const cached =
    (known ? (dataManager.getByTypeIdFromCache(known) as unknown as ContextEntity | null) : null) ??
    (dataManager.findInCache((e) => (e as ContextEntity).asset_ref === machine) as ContextEntity | null);
  if (cached || pathMisses.has(machine)) return cached;
  const e = (await dataManager.getEntityByPath(machine).catch(() => null)) as ContextEntity | null;
  if (e) pathHits.set(machine, e.typeId);
  else pathMisses.add(machine);
  return e;
}

/**
 * A document URL written with a PATH, as the URL of the record that file already
 * has — or null when it has none yet (or is not such a URL). One document keeps
 * one tab, and a tab is its address: without this a file shown before it had a
 * record and again after it sat in two tabs.
 */
export async function assetDocumentById(dock: DockPointer): Promise<DockPointer | null> {
  // A tab nested in a workspace is addressed by that workspace; it keeps the address it was given.
  const machine = dock.isPathDocument && !dock.hostProcessId ? dock.resourceVfsPath?.machinePath : null;
  if (!machine) return null;
  const entity = await entityAtPath(machine);
  // `/assets/entity` also answers the folder asset a file sits in — that is another document.
  return entity?.asset_ref === machine ? dock.documentById(entity.typeId) : null;
}

/** A nano-app is its page: an address that names one by its id, as an app or as an asset, is that file's. */
export async function nanoAppPage(dock: DockPointer): Promise<DockPointer | null> {
  const id = dock.targetTypeId;
  if (id?.type !== WebApp.type) return null;
  const app = (await dataManager.getByTypeId(id).catch(() => null)) as WebApp | null;
  if (!app?.page) return null;
  const page = DockPointer.forAssetEditor('file', app.page);
  const key = dock.options?.[STATE_KEY_PARAM];
  return key ? page.withOption(STATE_KEY_PARAM, key) : page;
}

/** Warm the cache by typeid, then push the resolved entity into context. */
async function ensureInContext(typeId: TypeId, keepProject = false): Promise<void> {
  const entity = await dataManager.getByTypeId(typeId).catch(() => null);
  // Fall back to a typeId-only context set if the fetch missed, so active state
  // is still derived from the URL even when the entity isn't cacheable.
  await setEntityContext((entity as ContextEntity | null) ?? { typeId }, keepProject);
}

export async function loadAssetRoute(
  pointer: string | undefined,
  options: {
    allowLocalWikiAlias?: boolean;
    wikiAuthority?: WikiAuthority;
    /** The URL names a project: the asset never switches it (see `setEntityContext`). */
    keepProject?: boolean;
  } = {},
): Promise<void> {
  if (!pointer) return; // assets list / no editor open — nothing to resolve.

  // `list/<typeName>`, `folder/<...>`, and `project-home` are browser views,
  // not single editor targets. They have no backing entity to warm into context
  // — the view resolves its own contents — so short-circuit before parsing
  // rather than letting AssetDocPointer.parse throw `unknown mode "list"` /
  // `unknown mode "folder"`.
  if (isBrowseListPointer(pointer)) return;

  let ptr: AssetDocPointer;
  try {
    ptr = AssetDocPointer.parse(pointer);
    ptr.validate();
  } catch (e) {
    console.warn('[load-asset] invalid asset pointer (view will handle):', pointer, e);
    return;
  }

  try {
    if (ptr.mode === AssetMode.WIKI) {
      const authority = options.wikiAuthority ?? 'local';
      // Reuse what this session already resolved (dock-loading I4). The one event
      // that changes the answer — creating the missing page — clears the result in
      // the view that creates it, so the next visit resolves afresh.
      const result =
        getWikiResolveResult(ptr.space, ptr.wikiName, authority) ??
        (await resolveWikiWord(ptr.space, ptr.wikiName, {
          allowLocalAlias: options.allowLocalWikiAlias,
          authority,
        }));
      setWikiResolveResult(ptr.space, ptr.wikiName, result, authority);
      if (result.kind === 'resolved') await ensureInContext(result.target_typeid, options.keepProject);
      return;
    }

    // EDITOR mode
    if (ptr.editor && isFileOnlyEditor(ptr.editor)) return; // file-only (code/html/media…), no backing entity.

    if (ptr.method === AssetRoutingMethod.TYPEID) {
      await ensureInContext(new TypeId(ptr.value), options.keepProject);
      return;
    }

    // VFS: resolve via the CHEAP exact path→entity lookup (`/assets/entity`,
    // `getEntityByPath`) — a pure indexed DB match, NOT the heavy
    // `/fs-records/discover` recovery scan (same cost class as the typeid
    // `getByTypeId` above, so "loaders must be fast" holds). This warms the
    // cache AND sets active context so vfs behaves like typeid/wiki.
    // `machinePath` (not `absVfsPath`) is the form `asset_ref` is stored in.
    // On a miss (not-yet-indexed) the view still self-resolves via
    // `AssetEditorRouter` → `EntityResolutionGate` → `useEntityByPath` (lazy
    // discover).
    const machine = VFSPath.parse(ptr.value).machinePath;
    if (machine) await setEntityContext(await entityAtPath(machine), options.keepProject);
  } catch (e) {
    console.warn('[load-asset] resolve failed (view will handle):', pointer, e);
  }
}
