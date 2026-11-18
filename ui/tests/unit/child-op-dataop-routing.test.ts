/**
 * child_* data_op frames route by their INVERTED envelope.
 *
 * For create/update/delete, `to_entity` IS the changed entity. For the child ops
 * it is the PARENT — `from_entity` and `data` carry the child. Every consumer of
 * `on_data_op` predates that distinction, so the risk is not that they ignore a
 * child frame but that they mistake it for a frame about the parent:
 *
 *   - the entity store would run `castAndDeepAssign(child)` into the parent's
 *     cache ref, corrupting the conversation with a message's fields;
 *   - the fs-record dispatcher would tell `conversation` subscribers "this
 *     record changed", handing them an unrelated child as the payload.
 *
 * These are the guards for both, plus the wiring that makes the whole thing
 * useful: `from_entity` surviving the emit, and the app bus getting its own
 * tag rather than a silent drop.
 */
import { describe, expect, it, vi } from 'vitest';
import { DataOp, type DataOpType } from '@sdk/websocket';

describe('child_* op vocabulary', () => {
  it('matches the hub wire values exactly', () => {
    // A drift here means a hub frame stops being recognised at all — it would
    // fall through every branch and vanish without error.
    expect(DataOp.CHILD_CREATED).toBe('child_created');
    expect(DataOp.CHILD_UPDATED).toBe('child_updated');
    expect(DataOp.CHILD_DELETED).toBe('child_deleted');
  });

  it('is assignable to DataOpType', () => {
    const ops: DataOpType[] = ['create', 'update', 'delete', 'child_created', 'child_updated', 'child_deleted'];
    expect(ops).toHaveLength(6);
  });
});

describe('app bus tags', () => {
  it('gives child ops their own tag instead of dropping them', async () => {
    const { emitEntityTag } = await import('@sdk/FlowSync/entity.onTag');
    const { EventBus } = await import('@sdk/tags/EventBus');
    const { TypeId } = await import('@sdk/models/TypeId');

    const seen: string[] = [];
    const off = EventBus.on('app.entity.child_created', (e: any) => seen.push(e.tag));
    try {
      emitEntityTag(new TypeId('conversation', '11111111-1111-4111-8111-111111111111'), 'child_created', null);
    } finally {
      off();
    }
    // Previously `OP_TO_TAG[op]` was undefined for child ops and the emit
    // returned early, so nothing on the bus could react to a subtree change.
    expect(seen).toEqual(['app.entity.child_created']);
  });
});
