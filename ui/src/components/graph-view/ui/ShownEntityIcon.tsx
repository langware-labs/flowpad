import { useShownType } from '@src/hooks/use-shown-types';
import { EntityIcon, type EntityIconProps } from './EntityIcon';

/**
 * `EntityIcon` of the type a row is SHOWN as: a document with statements draws the Statements icon.
 * A component, because tab chips are built outside a hook and kept: the answer is read when drawn.
 */
export function ShownEntityIcon({ type, id, ...props }: Omit<EntityIconProps, 'id'> & { id?: string | null }) {
  const shownType = useShownType();
  return <EntityIcon {...props} type={shownType(type, { id })} />;
}
