import { dataManager } from '../APIEntity';
import { ActionInfo } from '../models/ActionInfo';
import type { TypeId } from '../models/TypeId';

/** Make an icon that exists `target`'s own, in its file; `null`: it shows its type's icon again (docs/icons.md). */
export async function setOwnIcon(target: TypeId, icon: string | null): Promise<void> {
  const info = new ActionInfo('icon-set', target.type, target.id, 'POST');
  info.bodyParameters = { icon: icon ?? '' };
  await dataManager.callAction(info);
}
