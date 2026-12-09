/**
 * The local `image-edit` action (flow_sdk/app/actions/image_edit_action.py), one POST per step.
 */
import { ActionInfo, dataManager, FSRef, type TypeId } from '@sdk';

export interface ImageVersion {
  v: number;
  file: string;
  label: string;
  parent: number;
}

export type EditOperation = 'edit' | 'erase' | 'remove_background' | 'upscale';

export interface EditRequest {
  operation: EditOperation;
  instruction: string;
  mask_png?: string;
  image_size?: string;
  n: number;
  background?: 'opaque' | 'transparent';
}

export type EditResult =
  | { ok: true; files: string[]; base: string; cost_usd: number }
  | { ok: false; reason: string; error: string };

async function post<T>(node: TypeId, body: Record<string, unknown>): Promise<T> {
  const info = new ActionInfo('image-edit', node.type, node.id, 'POST');
  info.bodyParameters = body;
  return dataManager.callAction<Record<string, unknown>, T>(info);
}

export async function quoteEdit(node: TypeId, n: number, imageSize = '1K'): Promise<number> {
  const result = await post<{ usd: number }>(node, { op: 'quote', image_size: imageSize, n });
  return Number(result?.usd ?? 0);
}

export async function listVersions(node: TypeId, image: string): Promise<ImageVersion[]> {
  return (await post<{ versions: ImageVersion[] }>(node, { op: 'versions', image })).versions ?? [];
}

export async function runEdit(node: TypeId, image: string, request: EditRequest): Promise<EditResult> {
  return post<EditResult>(node, { op: 'edit', image, ...request });
}

export async function keepOption(node: TypeId, image: string, option: string, label: string): Promise<ImageVersion[]> {
  return (await post<{ versions: ImageVersion[] }>(node, { op: 'keep', image, option, label })).versions ?? [];
}

export async function saveVersion(
  node: TypeId,
  image: string,
  version: number,
  mode: 'new' | 'replace',
): Promise<string> {
  return (await post<{ file: string }>(node, { op: 'save', image, version, mode })).file;
}

/** Upload a browser-made PNG into `folder` on the node; returns its machine path. */
export async function uploadPng(node: TypeId, folder: string, name: string, blob: Blob): Promise<string> {
  const file = new File([blob], name, { type: 'image/png' });
  await new FSRef(folder, node, 'folder').uploadFile(file);
  return `${folder}/${name}`;
}
