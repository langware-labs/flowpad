export type JSONSchemaType = 'string' | 'number' | 'integer' | 'boolean' | 'object' | 'array' | 'null';

export type ActionType =
  | 'unknown'
  | 'create'
  | 'read'
  | 'update'
  | 'delete'
  | 'members'
  | 'get_related_workspace'
  | 'parents_path'
  | 'allocate';

/**
 * View-mode visibility tier — mirrors the backend ``ViewMode`` StrEnum
 * (flow_sdk/schema/view_mode.py) and the UI enum in view-mode-context.tsx.
 * A type's ``browseable_by`` is the *minimum* mode at which it is browseable
 * (cumulative: standard ⊂ advanced). null ⇒ never browseable. Developer-only
 * types are `dev_only` on top of their tier — Dev is a switch, not a tier.
 */
export type ViewMode = 'vibe' | 'standard' | 'advanced' | 'dev';

// Vibe is the lowest tier (simpler than Standard): a type required at 'standard'
// or above never shows in Vibe. The backend only emits standard/advanced as a
// type's `browseable_by` (its minimum tier); 'vibe' and 'dev' only appear here as
// the client's *current* tier ('dev' = developer mode on), so they just need a rank.
const VIEW_MODE_ORDER: Record<ViewMode, number> = { vibe: 0, standard: 1, advanced: 2, dev: 3 };

/** True iff a type whose ``browseable_by`` is ``required`` shows in ``current`` (cumulative).
 *  `current` `dev` means developer mode is on: it reaches every tier AND the
 *  `dev_only` types (pass `devOnly`). */
export function isBrowseableIn(
  required: ViewMode | null | undefined,
  current: ViewMode,
  devOnly = false,
): boolean {
  if (devOnly && current !== 'dev') return false;
  return required != null && VIEW_MODE_ORDER[current] >= VIEW_MODE_ORDER[required];
}

export interface JSONSchemaProperty {
  type?: JSONSchemaType;
  properties?: Record<string, JSONSchemaProperty>;
  items?: JSONSchemaProperty | JSONSchemaProperty[];
  required?: string[];
  const?: string;
  [key: string]: any;
}

/**
 * Complete reflection of the backend ``TypeInfo`` (schema_registry.py),
 * delivered one-per-type in the bootstrap ``types`` payload. ``schema`` carries
 * the JSON validation schema for entity-backed types (null otherwise); ``icon``
 * is the single source of truth for the lucide icon name (backend-owned).
 */
export type TypeShape =
  | FolderShape
  | { kind: 'file'; ext: string; also?: string[]; names?: string[] };

export type FolderShape = { kind: 'folder'; main: string | null };

/** True when an asset of this shape IS a directory (skill/task/mcp). Narrows,
 *  so a caller reads `main` off the shape without re-testing `kind`. */
export function isFolderShape(shape: TypeShape | null | undefined): shape is FolderShape {
  return shape?.kind === 'folder';
}

export interface TypeInfo {
  type_name: string;
  uid_field: string;
  index_fields: string[];
  defaults: Record<string, unknown>;
  indexed_by_default: boolean;
  browseable_by: ViewMode | null;
  /** Shown only with developer mode on, on top of `browseable_by` — Dev is a
   *  switch, not a tier (`flow_sdk/schema/view_mode.py`). */
  dev_only?: boolean;
  creatable: boolean;
  api_visible: boolean;
  /** Storage authority for shared asset bytes. Git-backed types publish their
   *  source tree and use entity VFS refs in cloud; embedded is the legacy path. */
  cloud_file_transport?: 'embedded' | 'git';
  icon: string | null;
  /** UX-friendly label for the type (e.g. "Skills"); backend-owned, null when the
   *  type has no curated label — callers fall back to `humanizeType(type_name)`. */
  display_name: string | null;
  parent_type: string | null;
  /** A type that only SHOWS rows of another: those of `type` whose list `field` (a dot path) is not empty.
   *  A document with statements is a `markdown` row shown as `statement_doc`. No row is stored under it. */
  view_of?: { type: string; field: string } | null;
  /** The field a thing of this type keeps an icon of its own in; null when it cannot have one. */
  icon_field?: string | null;
  /** The field the colour of that icon is in; null when it takes the colour of the text around it. */
  icon_color_field?: string | null;
  locations: string[];
  /**
   * Placement axis — mirrors `flow_sdk/fs_store/placement.py`. The backend is the
   * ONLY authority on where an asset lands on disk; the client reads these three
   * rather than keeping its own table of subfolders (which drifts silently the
   * moment a type is reclassified).
   *
   * - `asset_class` — 'shared' | 'harness' → mounts under a harness dot-dir;
   *   'repo' → `agentic-assets/<family>` (harness-less); 'internal' → bare at the
   *   scope root (project-only). Null for types with no on-disk layout.
   * - `harness` — only meaningful for `asset_class === 'harness'`.
   * - `family` — the family segment, e.g. `skills`, `commands`, `chart`.
   */
  asset_class?: 'internal' | 'harness' | 'shared' | 'none' | 'repo' | null;
  harness?: string | null;
  family?: string | null;
  /** Scope-relative subdir for the claude-default mount (e.g. `.claude/skills`,
   *  `agentic-assets/task`). Derived server-side from the three fields above. */
  main_subdir?: string | null;
  /** Backend-declared scope-relative asset mounts. */
  scan_mounts?: string[];
  /** THE on-disk shape declaration this type makes — mirrors `flow_sdk/schema/layout.py`
   *  `Folder.to_dict` / `File.to_dict`. `{kind:'folder', main:'SKILL.md'}`: the asset IS
   *  a directory (asset_ref is the folder; the Assets sidebar expands it into its file
   *  tree, and it can OWN nested assets under its own `agentic-assets/` — what the
   *  backend `repo_assets_fn` walker recurses into); `main` is its fixed inner file
   *  when one exists. `{kind:'file', ext:'.md'}`: the asset IS a single file. */
  shape?: TypeShape | null;
  /** The asset editor that opens this type (`'markdown'`, `'skill'`, …), declared
   *  once on the backend so the client never keeps a hand-maintained type→editor map. */
  editor?: string | null;
  /** The entity owns its backing file (re-rendered from the default body on every
   *  save, e.g. task/spec), so an orphaned row (file missing / no asset_ref) can
   *  self-heal with a single save. Defaults false for hand-edited files (markdown/skill). */
  owns_main_ref?: boolean;
  /** Reception seam: the verb the receive UI shows for this type — the install
   *  CTA reads ``"<reception_verb> the <typeLabel>"`` (e.g. "Set up the app"). */
  reception_verb?: string;
  /** Reception seam: the built-in skill that sets a received attachment of this
   *  type up in a Vibe session (null ⇒ it just opens). Presentational hint only —
   *  the backend owns the actual dispatch in ``Entity.setup_on_receive``. */
  setup_skill?: string | null;
  /** Reception seam: ``"auto"`` ⇒ row-only payload auto-installed at unpack
   *  (no review gate) — its chip navigates instead of opening the review modal. */
  receive_policy?: string | null;
  schema_hash: string;
  schema: JSONSchemaProperty | null;
}

export class JSONSchemaParser {
  schema: JSONSchemaProperty;

  constructor(schema: JSONSchemaProperty) {
    this.schema = schema;
  }
  get fieldNames(): string[] {
    return Object.keys(this.schema.properties || {});
  }
  private _fieldSet?: Set<string>;
  /** The listed fields, as a set (built once). */
  get fieldSet(): Set<string> {
    return (this._fieldSet ??= new Set(this.fieldNames));
  }
  get hasBlobs(): boolean {
    // check if one of the properties is a blob
    for (const key of this.fieldNames) {
      const property = this.getProperty(key);
      if (property && property.blob) {
        return true;
      }
    }
    return false;
  }
  get entity_type(): string | null {
    const typeProperty = this.getProperty('type');
    if (!typeProperty) {
      console.warn('Schema does not have a type property', this.schema);
      return null;
    }
    if (!typeProperty.const) {
      throw new Error('Schema type property is not a defined constant');
    }
    return typeProperty.const;
  }
  getProperty(propertyName: string): JSONSchemaProperty | null {
    return this.schema.properties ? this.schema.properties[propertyName] : null;
  }

  getPropertyType(propertyName: string): JSONSchemaType | null {
    const property = this.getProperty(propertyName);
    return property && property.type ? property.type : null;
  }

  isPropertyRequired(propertyName: string): boolean {
    return this.schema.required ? this.schema.required.includes(propertyName) : false;
  }

  parseAllProperties(): Record<string, JSONSchemaProperty> {
    return this.schema.properties || {};
  }
}
