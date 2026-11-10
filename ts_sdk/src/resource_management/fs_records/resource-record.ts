/**
 * ResourceRecord — mirrors Python `resource_management.api.ResourceRecord`.
 * Base interface for all filesystem-backed records (extends IResource).
 */
import type { IResource } from '../../IResource';
import type { Scope } from './scope';
import type { FsRecordRef } from './fs-record-ref';

/** Lifecycle status of a record. */
export enum ResourceStatus {
  ACTIVE = 'active',
  ARCHIVED = 'archived',
  DELETED = 'deleted',
}

/**
 * ResourceRecord extends IResource with filesystem-specific fields.
 * All field names use snake_case to match Python `to_dict()` output.
 */
export interface ResourceRecord extends IResource {
  /**
   * Whatever `status` this record's own indexer wrote — the WIRE shape of the
   * field, so per record type.
   *
   * Not `ResourceStatus`: that union is the archived/deleted lifecycle, and the
   * indexer writes other vocabularies into this key (e.g.
   * `fs_store/indexer/functions/claude_sessions.py:406` writes `"complete"`, a
   * run state). `FsRecord` types it the same way and subclasses narrow to their
   * own union — this shape is `FsRecord`'s CONSTRUCTOR parameter, so leaving it
   * as the enum made `new ClaudeSessionRecord({ status: 'complete' })` an error
   * even after the class allowed it. `ResourceStatus` remains the vocabulary a
   * lifecycle-owning record narrows to.
   */
  status?: string;

  /** Storage scope */
  scope: Scope | string;

  /** Absolute path to the JSON source file */
  source_file?: string;

  /** Absolute path to the record's directory or file */
  path?: string;

  /** Cloud entity ID for synced records */
  entity_id?: string;

  /** Raw JSON blob (extra / untyped data) */
  raw_json?: Record<string, unknown>;

  /** JSON-path within a multi-record source file */
  json_path?: string;

  /** References to child records */
  children_refs?: FsRecordRef[];

  /** Reference to parent record */
  parent_ref?: FsRecordRef;

  /** Reference to origin record (e.g. template this was cloned from) */
  origin_ref?: FsRecordRef;
}

/**
 * Derive a "stem" identifier from a record's type and id.
 * Format: `{type}-{id}` (matches Python `type_id_str`).
 */
export function recordStem(type: string, id: string): string {
  return `${type}-${id}`;
}
