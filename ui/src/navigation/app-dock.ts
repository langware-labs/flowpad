import type { AppRuntime } from '@src/hooks/flow-hooks';

// Re-exported, not re-declared: the runtime vocabulary has one owner
// (`useAppDisplay`), and consumers of the dock grammar get it from here.
export type { AppRuntime };
import { STATE_KEY_PARAM, type DockPointer } from './DockPointer';
import { ViewType } from '@src/types/ViewType';
import { withoutScopeFilterOptions } from '@sdk/utils/scope-filter';

export const APP_RUNTIME_PARAM = 'runtime';
/** The app's mount on the endpoint that serves it, when that is a placement's audience proxy. */
export const APP_ROUTE_PARAM = 'route';

/** The entity types an app dock may address. */
const APP_TYPES = new Set(['artifact', 'micro_app', 'service_endpoint']);

/** Whether an entity of `type` opens as a running app (`/dock/app/<typeid>`). */
export function isAppType(type: string | null | undefined): boolean {
  return !!type && APP_TYPES.has(type);
}

export interface AppDockAddress {
  /** Bare artifact uuid, for an app addressed by its source plane. */
  artifactId: string | null;
  /** Bare micro_app uuid, for a webapp ASSET addressed by its definition. */
  microAppId: string | null;
  /** Bare service_endpoint uuid, for an app addressed by what serves it — e.g. a
   *  dev server shown by port, which has no artifact and no definition. */
  endpointId: string | null;
  /** With `endpointId`: the app's mount on it, when the endpoint is a placement's audience proxy
   *  (`admin` / `app`) — every web app of a placement is a route of one of the two. Null for an
   *  endpoint that is a service of its own. */
  route: string | null;
  /** The user's runtime preference, if the URL pins one. */
  runtime: AppRuntime | null;
  /**
   * Everything else on the dock, handed to the APP as its query string.
   *
   * An app is told what to act on through its URL and nothing else — the source
   * editor is opened with `?source=<id>` and reads it there. `runtime` and the
   * project scope are excluded: they address the VIEWER (and which project is
   * current), not the app.
   */
  options: Record<string, string>;
  /** The page key on the dock, if any — the frame's address, never part of what the app acts on. */
  stateKey: string | null;
}

/**
 * Read an app dock's inputs off its pointer — the one place that grammar is split.
 *
 * `/dock/app/<artifact|micro_app|service_endpoint>-<uuid>[?runtime=dev|served][&route=<mount>]`.
 *
 * Every form resolves to what serves the app (`useAppDisplay`) — a route of its placement's
 * audience proxy — and none carries a port: a port belongs to whichever server happens to be up, so
 * one baked into the address goes stale the moment the server moves.
 *
 * - `artifact-<uuid>` — an app built from source. Its routes (a dev server, a
 *   served build) are found by `artifact_id`, and which one shows is derived.
 * - `micro_app-<uuid>` — a webapp ASSET, found by the route whose `webapp_id`
 *   names it. Addressing the definition is also what gives it a breadcrumb.
 * - `service_endpoint-<uuid>` + `route` — the proxy and the mount (a bare dev server
 *   shown by port); without `route`, an endpoint that is a service of its own.
 *
 * Null when the dock is not the APP view, or its pointer is missing, not a TypeId, or names some other type —
 * the caller renders nothing rather than guessing at an app.
 */
export function appDockAddress(dock: DockPointer | null): AppDockAddress | null {
  // `targetTypeId` is the documented accessor for "the entity this dock targets"
  // and already returns null instead of throwing on a malformed pointer.
  // Only the APP view runs an app: another view naming the same entity (its editor) is not an app dock.
  if (dock?.viewType !== ViewType.APP) return null;
  const target = dock.targetTypeId ?? null;
  if (!target?.id || !APP_TYPES.has(target.type)) return null;
  const {
    [APP_RUNTIME_PARAM]: pinned,
    [APP_ROUTE_PARAM]: route,
    [STATE_KEY_PARAM]: stateKey,
    ...passthrough
  } = withoutScopeFilterOptions(dock.options ?? {});
  const isEndpoint = target.type === 'service_endpoint';
  return {
    artifactId: target.type === 'artifact' ? target.id : null,
    microAppId: target.type === 'micro_app' ? target.id : null,
    endpointId: isEndpoint ? target.id : null,
    route: isEndpoint && typeof route === 'string' ? route : null,
    runtime: pinned === 'dev' || pinned === 'served' ? pinned : null,
    options: passthrough as Record<string, string>,
    stateKey: stateKey || null,
  };
}
