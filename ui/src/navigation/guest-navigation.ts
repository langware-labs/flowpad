import { isTypeId, TypeId } from '@sdk';
import { DockPointer } from './DockPointer';
import { buildDockPointer } from './entity-pointer';
import { tryParseDock } from './try-parse-dock';

/**
 * The dock a page shown in a frame (a served app, an HTML file) asks the host to open, or null: `{type: 'flowpad:navigate', address: '/dock/…'}`
 * (only a `/dock/` address that parses is honoured — a guest navigates the app, never the window to
 * an arbitrary URL), or `{…, typeid}` — an entity, opened where its type lives, inside the current
 * project: the same rule an entity chip follows (`buildDockPointer`, then rebased onto the project).
 */
export function guestNavigation(data: unknown, projectId?: string | null): DockPointer | null {
  const message = data as { type?: unknown; address?: unknown; typeid?: unknown } | null;
  if (message?.type !== 'flowpad:navigate') return null;
  if (typeof message.typeid === 'string' && isTypeId(message.typeid)) {
    const typeId = new TypeId(message.typeid);
    const pointer = buildDockPointer({ type: typeId.type, id: typeId.id }, undefined);
    return pointer ? DockPointer.rebaseAssetsOntoProject(pointer, projectId) : null;
  }
  if (typeof message.address !== 'string' || !message.address.startsWith('/dock/')) return null;
  return tryParseDock(message.address);
}
