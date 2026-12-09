import { FSRef } from '@sdk';
import { searchRecords, type SearchResult } from '@sdk/services/search-service';
import { basename, normalizePath } from '@src/components/asset-manager/asset-row-helpers';
import { LOCAL_COMPUTE_NODE } from '@src/navigation/asset-doc-types';
import { DockPointer } from '@src/navigation/DockPointer';
import { resultTypeId } from '@src/navigation/record-type-nav';
import { parseDockUrl } from '@src/navigation/url-builder';

/** Where a relative markdown link leads: a place to open, or files to suggest. */
export type SmartLinkAnswer =
  | { kind: 'open'; pointer: DockPointer }
  | { kind: 'suggest'; name: string; results: SearchResult[] };

/** The markdown editor for a search result, or null when it has no usable id. */
export function pointerForResult(r: SearchResult): DockPointer | null {
  const typeId = resultTypeId(r);
  return typeId ? DockPointer.forAssetEditorByTypeId('markdown', typeId) : null;
}

/** An in-app link (`/dock/…`, `/dev/…`) opens that route; null for a file path. */
export function pointerForAppLink(href: string): DockPointer | null {
  return parseDockUrl(new URL(href, 'http://flowpad.local').pathname) ? DockPointer.fromUrl(href) : null;
}

/**
 * Resolve a relative link from the document `from`.
 *
 * Fast lane: the path, relative to the document's own folder, when the target
 * file exists there. A document opened by its entity id (`markdown-<id>`) has a
 * ref that names the entity, not a machine, so its folder is taken from
 * `assetPath` (the entity's `asset_ref`) on this machine instead.
 * Slow lane: search records by the link's file name. One file with that exact
 * name opens directly; anything else is offered as suggestions.
 */
export async function resolveSmartLink(
  from: FSRef,
  href: string,
  assetType: string,
  assetPath?: string,
): Promise<SmartLinkAnswer> {
  const rel = decodeURIComponent(href.split(/[?#]/)[0]);
  const doc = from.localComputeNodeId ? from : assetPath?.startsWith('/') ? new FSRef(assetPath, LOCAL_COMPUTE_NODE) : null;
  if (doc) {
    const target = doc.parent.resolve(rel);
    if (await target.exists()) {
      return { kind: 'open', pointer: DockPointer.forAssetEditor(assetType, `/${target.path}`) };
    }
  }

  const file = basename(rel);
  const { results } = await searchRecords(file.replace(/\.md$/i, ''), { record_type: 'markdown', limit: 20 });
  const exact = results.filter(
    (r) => (r.asset_ref ? basename(normalizePath(r.asset_ref)) : `${r.name}.md`).toLowerCase() === file.toLowerCase(),
  );
  const only = exact.length === 1 ? pointerForResult(exact[0]) : null;
  if (only) return { kind: 'open', pointer: only };
  return { kind: 'suggest', name: file, results: exact.length ? exact : results.slice(0, 8) };
}
