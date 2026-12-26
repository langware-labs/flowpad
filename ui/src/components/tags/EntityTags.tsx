import { dataContext, type TypeId } from '@sdk';
import { useEntity } from '@src/hooks/entity-hooks';
import { TagField } from './quick/TagField';

/**
 * One entity's tags, editable in place. Each change is the entity's `tags`
 * action; the entity takes the list the backend answers with, and every
 * subscriber of that entity re-renders from it.
 */
export function EntityTags({ typeId, className }: { typeId: TypeId; className?: string }) {
  const entity = useEntity(typeId).data;
  // Tags are a desktop feature: the hub has no Tag type.
  if (!entity || !dataContext.caps.localFiles) return null;
  return (
    <div className={className} data-testid="entity-tags">
      <TagField
        tags={entity.tags ?? []}
        project={typeId.type === 'project' ? typeId.id : (entity as { project_id?: string | null }).project_id}
        onAdd={(tag) => entity.addTag(tag)}
        onReplace={(old, next) => entity.replaceTag(old, next)}
        onRemove={(tag) => entity.removeTag(tag)}
        openWhenEmpty
      />
    </div>
  );
}
