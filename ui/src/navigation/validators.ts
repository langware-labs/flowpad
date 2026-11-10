import { ViewType } from '../types/ViewType';

/**
 * Validate pointer for a given view type
 */
export function isValidView(viewType: string): boolean {
  return Object.values(ViewType).includes(viewType as ViewType);
}
