import type { TypeId } from '../models/TypeId';
import { targetOf } from '../tags/EventBus';
import { onNews } from '../tags/on-news';

/**
 * One row of an entity's context, as `GET .../context-relations` returns it
 * (the backend's `ContextRelationSpec`): a peer entity and which way the
 * context runs.
 */
export type ContextVia = 'static' | 'dynamic' | 'user';

export interface ContextRelation {
  /** `out` — this entity holds the peer; `in` — the peer holds it; `both`. */
  direction: 'in' | 'out' | 'both';
  /** The peer as `<type>-<id>`, and its type on its own. */
  typeid: string;
  type: string;
  name: string;
  /** How it is held: `shared` / `private` / `target` (comma-joined when several). */
  kind: string;
  /** The entry's role (`session`, `plan`), `''` when none. */
  role: string;
  /** How the entries came to be: `static` (structure), `dynamic` (linked by the system), `user` (a person's action). */
  via: ContextVia[];
  /** ISO time the entry was made, `''` when unknown. */
  time: string;
  /** ISO time the peer itself last changed, `''` when unknown. */
  updated: string;
  /** The worker a session runs on, `''` for anything else. */
  worker_type: string;
}

/** Call `handler` whenever the context relations of `typeId` must be read again: a link was added or removed, in
 *  either direction. Said only while the entity is watched. */
export function onContextChanged(typeId: TypeId, handler: () => void): () => void {
  return onNews('context.changed', handler, targetOf(typeId.type, typeId.id));
}
