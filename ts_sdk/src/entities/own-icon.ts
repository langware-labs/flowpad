import { dataManager } from '../APIEntity';
import { ActionInfo } from '../models/ActionInfo';
import type { TypeId } from '../models/TypeId';

/** Make an icon that exists `target`'s own; `null`: it shows its type's icon again (docs/icons.md). `color` is for a
 *  type that keeps one (`icon_color_field`): `null` takes it away, and without it the icon keeps the one it has. */
export async function setOwnIcon(target: TypeId, icon: string | null, color?: string | null): Promise<void> {
  const info = new ActionInfo('icon-set', target.type, target.id, 'POST');
  info.bodyParameters = { icon: icon ?? '', ...(color === undefined ? {} : { color: color ?? '' }) };
  await dataManager.callAction(info);
}
