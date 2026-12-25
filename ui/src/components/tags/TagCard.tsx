import { useState } from 'react';
import { useLingui, Trans } from '@lingui/react/macro';
import { useMutation } from '@tanstack/react-query';
import { Pencil } from 'lucide-react';
import { dataManager } from '@sdk';
import { RESERVED_TAG_ROOTS, Tag } from '@sdk/entities/tag';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { IconWithBadge } from '@src/components/graph-view/icons/IconWithBadge';
import { ColorPicker } from '@src/components/ui/color-picker';
import { IconGrid } from '@src/components/ui/icon-picker';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { errorMessage } from '@src/lib/error-message';
import { lucideByName } from '@src/lib/lucide-by-name';
import { itemCount, subtagCount, type TagBranch } from './tag-browser-model';
import { number } from './tag-browser-parts';

export function TagMark({ tag }: { tag: Pick<TagBranch, 'color' | 'iconKey'> }) {
  return (
    <span className="tb-mark" style={{ color: tag.color ?? undefined }}>
      <IconWithBadge
        Base={iconForType('tag')}
        Badge={tag.iconKey ? lucideByName(tag.iconKey) : null}
        badgeClassName="tb-badge"
      />
    </span>
  );
}

type CardProps = { tag: TagBranch; type: string; onEditing?: (editing: boolean) => void };

export function TagCard({ tag, type, onEditing }: CardProps) {
  const { t } = useLingui();
  const [editing, setEditing] = useState(false);
  function edit(value: boolean) {
    setEditing(value);
    onEditing?.(value);
  }
  if (editing) return <TagEditor tag={tag} close={() => edit(false)} />;

  const editable = tag.name && !tag.system && (tag.entityId || !RESERVED_TAG_ROOTS.has(tag.name.split('.')[0]));
  const descendants = subtagCount(tag, type);
  const count = itemCount(tag, type);
  return (
    <div className="tb-card">
      <h2>
        {tag.name && <TagMark tag={tag} />}
        {tag.name ? tag.label : t`All tags`}
      </h2>
      {tag.name && <code dir="ltr">{tag.name}</code>}
      <div className="tb-counts">
        {(!!descendants || !tag.items.size || type === 'tag') && (
          <span>
            {number(descendants)} {!tag.name ? t`tags` : descendants === 1 ? t`subtag` : t`subtags`}
          </span>
        )}
        {type !== 'tag' && (
          <span>
            {number(count)} {count === 1 ? t`item` : t`items`}
          </span>
        )}
      </div>
      {tag.description && <p dir="auto">{tag.description}</p>}
      {tag.name && !tag.items.size && tag.events > 0 && (
        <p>
          <Trans>{number(tag.events)} events observed</Trans>
        </p>
      )}
      {editable && (
        <button onClick={() => edit(true)}>
          <Pencil />
          {t`Edit`}
        </button>
      )}
    </div>
  );
}

function TagEditor({ tag, close }: { tag: TagBranch; close: () => void }) {
  const { t } = useLingui();
  const [title, setTitle] = useState(tag.title);
  const [description, setDescription] = useState(tag.description);
  const [color, setColor] = useState(tag.color);
  const [iconKey, setIconKey] = useState(tag.iconKey);
  const save = useMutation({
    mutationFn: async () => {
      const fields = { title: title.trim() || null, description: description.trim() || null, color, icon_key: iconKey };
      // A path inferred from a document has no definition until its first save.
      if (!tag.entityId) return new Tag({ name: tag.name, ...fields }).save();
      const row = await Tag.getById(tag.entityId);
      if (!row) throw new Error(t`Tag ${tag.name} is unavailable.`);
      await dataManager.save(row.typeId, [], { ...row.toJSON(), ...fields });
    },
    onSuccess: close,
  });
  return (
    <form
      className="tb-card"
      onSubmit={(e) => {
        e.preventDefault();
        if (!save.isPending) save.mutate();
      }}
      onKeyDown={(e) => {
        e.stopPropagation();
        if (e.key === 'Escape' && !save.isPending && e.currentTarget.contains(e.target as Node)) close();
      }}
    >
      <h2>
        <TagMark tag={{ color, iconKey }} />
        <input
          autoFocus
          aria-label={t`Title`}
          value={title}
          placeholder={tag.title ? t`Title` : tag.label}
          onChange={(e) => setTitle(e.target.value)}
        />
      </h2>
      <code dir="ltr">{tag.name}</code>
      <textarea
        rows={3}
        dir="auto"
        aria-label={t`Description`}
        placeholder={t`Description`}
        value={description}
        onChange={(e) => setDescription(e.target.value)}
      />
      {save.error && <p role="alert">{errorMessage(save.error, t`Could not save tag`)}</p>}
      <div className="tb-actions">
        <Popover>
          <PopoverTrigger>{t`Color`}</PopoverTrigger>
          <PopoverContent>
            <ColorPicker value={color} onChange={setColor} />
          </PopoverContent>
        </Popover>
        <Popover>
          <PopoverTrigger>{t`Icon`}</PopoverTrigger>
          <PopoverContent>
            <IconGrid value={iconKey} onChange={setIconKey} />
          </PopoverContent>
        </Popover>
        <button type="submit" disabled={save.isPending}>{t`Save`}</button>
        <button type="button" disabled={save.isPending} onClick={close}>{t`Cancel`}</button>
      </div>
    </form>
  );
}
