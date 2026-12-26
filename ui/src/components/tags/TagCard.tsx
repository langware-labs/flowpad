import { useState } from 'react';
import { useLingui, Trans } from '@lingui/react/macro';
import { Pencil, X } from 'lucide-react';
import { RESERVED_TAG_ROOTS } from '@sdk/entities/tag';
import { TagEditForm, TagMark } from './quick/TagEditForm';
import { TagStatusBadge } from './quick/TagStatusBadge';
import { itemCount, subtagCount, type TagBranch } from './tag-browser-model';
import { number } from './tag-browser-parts';

type CardProps = {
  tag: TagBranch;
  type: string;
  onEditing?: (editing: boolean) => void;
  inbox?: { onClose: () => void; onSaved: (name: string) => void };
};

export function TagCard({ tag, type, onEditing, inbox }: CardProps) {
  const { t } = useLingui();
  const [editing, setEditing] = useState(false);
  function edit(value: boolean) {
    setEditing(value);
    onEditing?.(value);
  }
  if (editing) {
    return (
      <TagEditForm
        tag={tag}
        inbox={!!inbox}
        onSaved={(name) => {
          edit(false);
          inbox?.onSaved(name);
        }}
        onCancel={() => {
          edit(false);
          inbox?.onClose();
        }}
      />
    );
  }

  const editable = tag.name && !tag.system && (tag.entityId || !RESERVED_TAG_ROOTS.has(tag.name.split('.')[0]));
  const descendants = subtagCount(tag, type);
  const count = itemCount(tag, type);
  return (
    <div className="tb-card">
      <h2>
        {tag.name && <TagMark tag={tag} />}
        {tag.name ? tag.label : t`All tags`}
        {inbox && (
          <button className="ms-auto" aria-label={t`Close`} onClick={inbox.onClose}>
            <X />
          </button>
        )}
      </h2>
      {tag.name && (
        <div className="tag-name">
          <code dir="ltr">{tag.name}</code>
          <TagStatusBadge status={tag.status} />
        </div>
      )}
      <div className="tb-counts">
        {!inbox && (!!descendants || !tag.items.size || type === 'tag') && (
          <span>
            {number(descendants)} {!tag.name ? t`tags` : descendants === 1 ? t`subtag` : t`subtags`}
          </span>
        )}
        {inbox ? (
          <span>{count === 1 ? t`1 message` : t`${number(count)} messages`}</span>
        ) : (
          type !== 'tag' && (
            <span>
              {number(count)} {count === 1 ? t`item` : t`items`}
            </span>
          )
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
