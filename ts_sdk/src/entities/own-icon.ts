import { dataManager } from '../APIEntity';
import apiClient from '../client';
import { ActionInfo } from '../models/ActionInfo';
import type { TypeId } from '../models/TypeId';

/** Make an icon that exists `target`'s own, in its file; `null`: it shows its type's icon again (docs/icons.md). */
export async function setOwnIcon(target: TypeId, icon: string | null): Promise<void> {
  const info = new ActionInfo('icon-set', target.type, target.id, 'POST');
  info.bodyParameters = { icon: icon ?? '' };
  await dataManager.callAction(info);
}

/** The type of the row a file has when it is no asset: a nano-app is one. */
export const FILE_TYPE = 'file';

/** An `.html` file that is a nano-app: its row, and what its manifest calls it. */
export interface NanoAppFile {
  typeid: string;
  title: string;
  icon: string;
  icon_pack: string;
}

/** The nano-app the file at `path` is; null for any other file. */
export const nanoAppAt = (path: string): Promise<NanoAppFile | null> =>
  apiClient.get<NanoAppFile | null>('/assets/nano-app', { params: { path } });
