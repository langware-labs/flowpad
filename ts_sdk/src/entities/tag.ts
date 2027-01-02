import { APIEntity, dataManager, registerEntity } from '../APIEntity';
import { ActionInfo } from '../models/ActionInfo';
import { IEntity, EntityMerge } from '../IEntity';
import apiClient from '../client';
import type { ApiWarning } from '../ApiResponse';

/**
 * System-owned first segments — keep in lockstep with
 * `flow_sdk/builtin/tag.py` RESERVED_ROOTS. A non-system actor may not
 * create a tag under these; the backend save gate enforces it. This mirror
 * only lets UI surfaces suppress an affordance the backend would reject.
 */
export const RESERVED_TAG_ROOTS: ReadonlySet<string> = new Set([
  'entity',
  'hub',
  'node',
  'agent',
  'graph_workflow',
  'app',
  'ingest',
  'message',
  'application',
  'workload',
  'resource',
  'content',
  'datasource',
  'gcp',
]);

export interface ITag extends IEntity {
  color?: string | null;
  icon_key?: string | null;
  stream_inbox?: boolean;
  /** Canonical dot-separated tag name (the natural key — id is uuid5 of it). */
  name?: string | null;
  /** UX display label. */
  title?: string | null;
  /** What events/things under this tag mean. */
  description?: string | null;
  /** Who stands behind it; absent = nobody said. */
  status?: TagStatus | null;
  /** Canonical successor name when this tag was renamed (name IS identity). */
  alias_of?: string | null;
  /** Hidden from authoring surfaces. */
  deprecated?: boolean;
  /** Shipped system-vocabulary tag (seeded; reserved-root enforcement keys off it). */
  system?: boolean;
}

/** Who stands behind a tag, like a statement's basis. */
export type TagStatus = 'proposed' | 'stated' | 'agreed';

export type TagFields = Partial<Pick<ITag, 'title' | 'description' | 'color' | 'icon_key' | 'status' | 'stream_inbox'>>;

/** One tag of an ontology, as that ontology writes it (`tags.node`). */
export interface TagNode {
  name: string;
  /** The definition's row; null = only used, nobody defined it. */
  id: string | null;
  title: string | null;
  description: string | null;
  color: string | null;
  icon_key: string | null;
  status: TagStatus | null;
  system: boolean;
  stream_inbox: boolean;
  /** How many things carry exactly this tag. */
  count: number;
  /** The names it was renamed from: a thing tagged with one of them gets this tag. */
  was: string[];
}

/** Whether what a tag says can be changed here: Flowpad's own never, nor one agreed between people. */
export const isTagEditable = ({
  name,
  id,
  system,
  status,
}: Pick<TagNode, 'name' | 'system' | 'status'> & { id?: string | null }) =>
  !!name && !system && status !== 'agreed' && (!!id || !RESERVED_TAG_ROOTS.has(name.split('.')[0]));

/** `tags.usage`: `places` counts each kind (`message`, `automation`, `code`, or an entity type). */
export interface TagUsage {
  name: string;
  count: number;
  places: Record<string, number>;
}

/** `tags.rename`. With `failed`, the same rename again finishes those files. */
export interface TagRename {
  name: string;
  was: string;
  changed: number;
  failed: { path: string; reason: string }[];
}

async function call<T>(name: string, method: 'GET' | 'POST', said: Record<string, unknown>): Promise<T> {
  const action = new ActionInfo(name, 'tag', null, method);
  const { project, ...rest } = said;
  const given = Object.fromEntries(
    Object.entries({ ...rest, project: project || undefined }).filter(([, value]) => value !== undefined),
  );
  if (method === 'GET') action.queryParameters = given;
  else action.bodyParameters = given;
  return (await dataManager.callAction<unknown, T>(action)) as T;
}

/** The blocks of a statement doc, as `lw_spec.py` defines them. */
export interface StatementException {
  text: string;
  why?: string | null;
  about?: string[];
}

export interface Statement {
  text: string;
  basis?: 'stated' | 'proven' | 'proposed' | null;
  issues?: string[];
  about?: string[];
  exceptions?: StatementException[];
}

export interface StatementsBlock {
  tag?: string;
  depends_on?: string[];
  statements: Statement[];
  requirements?: { text: string }[];
}

export interface TestDebugBlock extends Omit<StatementsBlock, 'requirements'> {
  sites?: { rel_path: string; line?: number | null; note?: string | null }[];
  proven?: string | null;
}

/** What `Tag.statements` answers; all null when the tag has no doc in the project, `kind` and `block` null when
 *  its doc holds no valid block for it. */
export interface TagStatements {
  kind: 'statements' | 'test_debug' | null;
  block: StatementsBlock | TestDebugBlock | null;
  path: string | null;
  revision: string | null;
}

/** The body of `Tag.put` */
export interface TagPut {
  project_id: string;
  kind?: 'statements' | 'test_debug';
  /** The whole block, as `flow tag put --json` takes it. */
  block: StatementsBlock | TestDebugBlock;
  /** The revision of the doc that was read (`statements()`, or the last write); null when there is no doc. */
  expected_revision?: string | null;
}

/** The body of `Tag.drop` */
export interface TagDrop {
  project_id: string;
  expected_revision: string;
}

/** What `Tag.put` and `Tag.drop` answer. */
export interface TagWriteResult {
  path: string;
  revision: string;
  removed_exceptions: StatementException[];
  /** `not_indexed`: the doc is written, but the tag's context does not list it yet. */
  warnings: ApiWarning[];
}

// `implements ITag` only checks the class; it contributes no members, so every
// field declared solely on ITag read as "does not exist". deepAssign populates
// them from the wire — this merge makes them part of the class type.
// eslint-disable-next-line @typescript-eslint/no-empty-object-type
export interface Tag extends EntityMerge<ITag> {}

/**
 * A blessed dot-taxonomy tag — OPTIONAL enrichment of a tag name. The
 * system works with anonymous tags (plain strings validated by
 * `tags/grammar`); a Tag entity exists only where a name deserves
 * documentation, display, namespace ownership, or hub sync.
 *
 * Mirrors `flow_sdk.builtin.tag.Tag`. Query via dataManager like any
 * type; the taxonomy tree is derived with `tagTree()` — never stored.
 */
@registerEntity
export class Tag extends APIEntity<Tag> implements ITag {
  color: string | null = null;
  icon_key: string | null = null;
  stream_inbox = false;
  title: string | null = null;
  description: string | null = null;
  status: TagStatus | null = null;
  alias_of: string | null = null;
  deprecated: boolean = false;
  system: boolean = false;
  static type: string = 'tag';

  /** Include shipped vocabulary when rendering the optional Flowpad message tags. */
  static async definitions(): Promise<ITag[]> {
    return (await apiClient.get<ITag[]>('/graph/tag', { params: { include_system: true } })) ?? [];
  }

  /** What `[[name]]` means as a tag in a document of `project` (a page with the name wins); absent, every tag's name. */
  static async names(project?: string | null): Promise<string[]> {
    const params = project ? { project } : {};
    return (await apiClient.get<{ names?: string[] }>('/api/v1/tags/names', { params }))?.names ?? [];
  }

  /** The names of all ontologies, as their things carry them: to find things by, not to change. */
  static async everywhere(): Promise<TagNode[]> {
    const blank = { id: null, title: null, description: null, color: null, icon_key: null, status: null };
    return (await Tag.names()).map((name) => ({ ...blank, name, system: false, stream_inbox: false, count: 0, was: [] }));
  }

  // The tag interface: the same calls, names and answers as `flow_sdk/builtin/tag.py`, held to the same contract
  // (`tests/fixtures/tag_ops_contract.json`). `project` is the id of the project the name is written in; absent, it
  // is the person's own tag: a message's, or one on a thing in no project.

  /** Every tag of the ontology, defined or in use, with how many things carry it. */
  static async tree(project?: string | null): Promise<TagNode[]> {
    return (await call<{ tags: TagNode[] }>('tree', 'GET', { project })).tags;
  }

  /** Where the tag and those under it are kept: what a rename would change. */
  static usage(name: string, project?: string | null): Promise<TagUsage> {
    return call('usage', 'GET', { name, project });
  }

  /** The definition of `name`, made when there is none; an existing one is answered as it is. */
  static define(name: string, fields: TagFields = {}, project?: string | null): Promise<ITag> {
    return call('define', 'POST', { ...fields, name, project });
  }

  /** Change what a tag says about itself; makes the definition when there is none. */
  static edit(name: string, fields: TagFields, project?: string | null): Promise<ITag> {
    return call('edit', 'POST', { ...fields, name, project });
  }

  /** The tag and those under it, everywhere in its ontology. Files that could not be changed are in `failed`. */
  static rename(name: string, to: string, project?: string | null): Promise<TagRename> {
    return call('rename', 'POST', { name, new: to, project });
  }

  /** Remove the definition. `detach` also takes it off the messages and turns the automations it starts off. */
  static async remove(name: string, { project, detach }: { project?: string | null; detach?: boolean } = {}) {
    await call<null>('remove', 'POST', { name, project, detach });
  }

  /** The tag's block in a project, the doc it is in and the revision the next write sends. */
  async statements(projectId: string): Promise<TagStatements> {
    const action = new ActionInfo('statements', Tag.type, this.id, 'GET');
    action.queryParameters = { project_id: projectId };
    return (await dataManager.callAction<unknown, TagStatements>(action))!;
  }

  /** `flow tag put` for this tag in a project; creates the doc when there is none. Fails with a 409 on a stale
   *  revision, and with a 400 carrying `data.problems` when the block is refused. */
  async put(body: TagPut): Promise<TagWriteResult> {
    const action = new ActionInfo('put', Tag.type, this.id, 'POST');
    action.bodyParameters = { ...body };
    const { data, warnings } = await dataManager.callActionWithWarnings<Omit<TagWriteResult, 'warnings'>>(action);
    return { ...data, warnings };
  }

  /** `flow tag drop` for this tag in a project. The doc stays. Fails as `put` does. */
  async drop(body: TagDrop): Promise<TagWriteResult> {
    const action = new ActionInfo('drop', Tag.type, this.id, 'POST');
    action.bodyParameters = { ...body };
    const { data, warnings } = await dataManager.callActionWithWarnings<Omit<TagWriteResult, 'warnings'>>(action);
    return { ...data, warnings };
  }

  constructor(entity: Partial<ITag> = {}) {
    super(entity);
    this.color = entity.color ?? null;
    this.icon_key = entity.icon_key ?? null;
    this.stream_inbox = entity.stream_inbox ?? false;
    this.title = entity.title ?? null;
    this.description = entity.description ?? null;
    this.status = entity.status ?? null;
    this.alias_of = entity.alias_of ?? null;
    this.deprecated = entity.deprecated ?? false;
    this.system = entity.system ?? false;
  }
}
