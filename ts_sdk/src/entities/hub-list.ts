import { buildDetached, dataManager } from '../APIEntity';
import type { IEntity } from '../IEntity';
import { ActionInfo } from '../models/ActionInfo';

/**
 * Every row of `type` the caller reaches ON THE HUB, with their role on each, read through a desktop. Throws when the
 * hub refuses or cannot be reached: a desktop's own rows never stand in for it. The rows stay out of the cache
 * (`buildDetached`).
 */
export async function listOnHub<T extends object>(type: string, build: (row: IEntity) => T): Promise<T[]> {
  const info = new ActionInfo('', type, null, 'GET');
  info.hubOnly = true;
  info.queryParameters = { expand: 'permissions' };
  const rows = await dataManager.callAction<undefined, IEntity[]>(info);
  return rows.map((row) => buildDetached(() => build(row)));
}
