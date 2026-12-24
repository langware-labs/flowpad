import { APIEntity, dataManager, registerEntity } from '../APIEntity';
import { ActionInfo } from '../models/ActionInfo';
import { IEntity, EntityMerge } from '../IEntity';
import apiClient from '../client';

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
  stream_inbox?: boolean;
  /** Canonical dot-separated tag name (the natural key — id is uuid5 of it). */
  name?: string | null;
  /** UX display label. */
  title?: string | null;
  /** What events/things under this tag mean. */
  description?: string | null;
  /** Canonical successor name when this tag was renamed (name IS identity). */
  alias_of?: string | null;
  /** Hidden from authoring surfaces. */
  deprecated?: boolean;
  /** Shipped system-vocabulary tag (seeded; reserved-root enforcement keys off it). */
  system?: boolean;
}

export type TagStatementsKind = 'statements' | 'test_debug';

/** A case the statement's owner allows although it breaks the statement. */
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

/** A tag's whole block, as `flow tag put --json` takes it. Mirrors `lw_spec.py`; the backend validates it. */
export interface TagStatementsBlock {
  depends_on?: string[];
  statements: Statement[];
  /** A `statements` block only. */
  requirements?: { text: string }[];
  /** A `test_debug` block only. */
  sites?: { rel_path: string; line?: number | null; note?: string | null }[];
  proven?: string | null;
}

/** A tag's block in one project and the doc it is in. Mirrors `TagStatementsSpec`. */
export interface TagStatements {
  tag: string;
  kind: TagStatementsKind | null;
  /** Null when the doc holds no block for the tag. */
  block: (TagStatementsBlock & { tag: string }) | null;
  /** Null when no doc in the project carries the tag. */
  path: string | null;
  typeid: string | null;
  /** Send it back with the next write. */
  revision: string | null;
  /** After a put: the exceptions the old block held and the new one does not. */
  removed_exceptions: { statement: string; exception: StatementException }[];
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
  stream_inbox = false;
  title: string | null = null;
  description: string | null = null;
  alias_of: string | null = null;
  deprecated: boolean = false;
  system: boolean = false;
  static type: string = 'tag';

  /** Include shipped vocabulary when rendering the optional Flowpad message tags. */
  static async definitions(): Promise<ITag[]> {
    return (await apiClient.get<ITag[]>('/graph/tag', { params: { include_system: true } })) ?? [];
  }

  async renameMessageTag(fields: { name: string; title?: string; description?: string; color?: string }): Promise<void> {
    const action = new ActionInfo('rename-message-tag', Tag.type, this.id, 'POST');
    action.bodyParameters = fields;
    await dataManager.callAction(action);
  }

  async deleteMessageTag(): Promise<void> {
    await dataManager.callAction(new ActionInfo('delete-message-tag', Tag.type, this.id, 'POST'));
  }

  async messageTagImpact(): Promise<{ messages: number; automations: number }> {
    return (await dataManager.callAction<unknown, { messages: number; automations: number }>(new ActionInfo('message-tag-impact', Tag.type, this.id, 'GET')))!;
  }

  /** The tag's statements in a project, and the doc they are in. */
  async statements(projectId: string): Promise<TagStatements> {
    const action = new ActionInfo('statements', Tag.type, this.id, 'GET');
    action.queryParameters = { project_id: projectId };
    return (await dataManager.callAction<unknown, TagStatements>(action))!;
  }

  /**
   * Write the tag's whole block, as `flow tag put` does. `revision` is the one `statements()` answered:
   * null creates the doc in the project's `docs`. Refused with a 409 when the doc changed since, and with a
   * 400 carrying `data.problems` when the block is not valid.
   */
  async putStatements(
    projectId: string,
    block: TagStatementsBlock,
    revision: string | null,
    kind: TagStatementsKind = 'statements',
  ): Promise<TagStatements> {
    const action = new ActionInfo('put-statements', Tag.type, this.id, 'POST');
    action.bodyParameters = { project_id: projectId, block, kind, expected_revision: revision };
    return (await dataManager.callAction<unknown, TagStatements>(action))!;
  }

  /** Remove the tag's block, as `flow tag drop` does. The doc stays. Refused as `putStatements` is. */
  async dropStatements(projectId: string, revision: string | null): Promise<TagStatements> {
    const action = new ActionInfo('drop-statements', Tag.type, this.id, 'POST');
    action.bodyParameters = { project_id: projectId, expected_revision: revision };
    return (await dataManager.callAction<unknown, TagStatements>(action))!;
  }

  constructor(entity: Partial<ITag> = {}) {
    super(entity);
    this.color = entity.color ?? null;
    this.stream_inbox = entity.stream_inbox ?? false;
    this.title = entity.title ?? null;
    this.description = entity.description ?? null;
    this.alias_of = entity.alias_of ?? null;
    this.deprecated = entity.deprecated ?? false;
    this.system = entity.system ?? false;
  }
}
