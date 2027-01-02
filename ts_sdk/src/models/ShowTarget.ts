/**
 * The `flow show` display-target contract.
 *
 * Its own module, not a member of `process/agentic-process.ts`: this is the
 * shape of a backend payload (`flow_sdk/core/display_target.py`), not something
 * a process owns, and four separate declarations of it had already drifted
 * apart across the tree. `APIEntity` needs it too — for `ReceiveShowTarget` —
 * and reaching into a SUBCLASS's module from the base class for a type would be
 * a (type-only, but real) circular import.
 */

import type { NavigationCause } from '../tabs/navigation-cause';

/**
 * Where a show is presented — decided by the backend (`tab.show_placement`) and
 * stamped on the live `on_show` event (`placement`) and, for a client that mounts
 * later, beside `last_shown` (`context_data.show_placement`).
 */
export interface ShowPlacement {
  /** The calling process's own open tab, or null (no tab: a background agent). */
  tab_id: string | null;
  /** That tab is a HOST (Vibe) tab: its Display pane pins the target, a screen nests under it. */
  host: boolean;
  /** The calling process's project (null: a global process). */
  project_id: string | null;
  /** That tab is on Vibe `auto`: it becomes a Vibe tab now, and the target is presented inside it. */
  enter?: boolean;
  /** Live only. Answer this request once tab placement completes. */
  request_id?: string;
  /** Why it is shown: the tab it opens has the same one. */
  cause?: NavigationCause;
}

/**
 * Resolved `flow show` display target — the payload of the `on_show` entity
 * event, produced by the backend's `resolve_display_target`
 * (flow_sdk/core/display_target.py). Discriminated by `kind`.
 */
export interface ShowTarget {
  /** Live `on_show` only: the durable copy keeps it beside the target (`show_placement`). */
  placement?: ShowPlacement;
  /** Mirrors python `DisplayTargetKind` (flow_sdk/core/display_target.py). */
  kind?: 'entity' | 'vfs' | 'app' | 'shell' | string;
  /** entity: canonical `<type>-<id>` string. */
  typeid?: string;
  /** The ranked web editor that opens this entity as its subject. */
  editor_typeid?: string;
  type?: string;
  id?: string;
  /** entity (when shown by path) | vfs: the resolved absolute path. */
  path?: string;
  /** vfs: the path is a folder — it opens in the folder browser, not as a file. */
  is_dir?: boolean;
  /** url: an ordinary HTTP(S) page, independent of a process runtime. */
  url?: string;
  /** Source location carried through to the existing file/asset editors. */
  line?: number;
  column?: number;
  /** app: the ServiceEndpoint the display loads — its dev server (`dev`) or the
   *  folder we serve (`served`). Absent only while nothing serves the app. */
  endpoint_id?: string;
  /** app: the app's mount on that endpoint, when it is a placement's audience proxy (`admin` /
   *  `app`) — the address is the pair. Absent for a service that is an endpoint of its own. */
  route?: string;
  /** app: the Artifact, when the app was shown by it — the endpoint above is
   *  derived from its live endpoints, never pinned into the target (`_app_payload`). */
  artifact_id?: string;
  /** app: the webapp DEFINITION, when the app was shown by its asset (`_asset_app_payload`). */
  micro_app_id?: string;
  /** app: how the endpoint serves. `dev` = a server on a port (loaded at its own
   *  origin), `served` = a folder we serve, `unbuilt` = nothing serves it yet. */
  runtime?: 'dev' | 'served' | 'unbuilt';
  /** Display label the backend resolved for the target (artifact/app/entity
   *  name, falling back to its title). */
  name?: string;
  /** The state key the opener minted for a page this target runs (`with_state_key`): it rides the dock as
   *  `stateKey`, so the app opens the page without asking. */
  state_key?: string;
  /** dock: a SCREEN — the frontend's own dock-address fields, so the client
   *  builds its DockPointer without re-parsing a URL. */
  view_type?: string;
  pointer?: string | null;
  options?: Record<string, string> | null;
  page?: string;
}

/** Mirrors python `FileChoice` (flow_sdk/schema/data_spec/file_choices_spec.py). */
export interface FileChoice {
  path: string;
  /** What tells it from the others: its folder, from the searched one down. */
  folder: string;
}

/** The answer to a clicked file name that several files have, newest first — the person picks one. */
export interface FileChoices {
  kind: 'files';
  files: FileChoice[];
}

/**
 * One entry in a process's display history — `context_data.display_stack`. The
 * backend flattens the `flow show` target and stamps it with `shown_at`, so an
 * entry IS a {@link ShowTarget} plus its server timestamp. Newest last.
 */
export interface DisplayEntry extends ShowTarget {
  /** ISO 8601 server timestamp — when the agent showed this target. */
  shown_at?: string;
}
