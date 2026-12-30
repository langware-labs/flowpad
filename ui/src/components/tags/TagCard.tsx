import { useState, type ComponentProps, type ReactNode } from 'react';
import { useLingui, Trans } from '@lingui/react/macro';
import { Pencil, X } from 'lucide-react';
import { isTagEditable } from '@sdk/entities/tag';
import { TagEditForm, TagMark, tagColor } from './quick/TagEditForm';
import { TagStatusBadge } from './quick/TagStatusBadge';
import { itemCount, subtagCount, type TagBranch } from './tag-browser-model';
import { number } from './tag-browser-parts';

type CardProps = {
  tag: TagBranch;
  type: string;
  onEditing?: (editing: boolean) => void;
  streamInbox?: { onClose: () => void; onSaved: (name: string) => void };
  /** A place where more is done with a tag than looking at it and editing it. */
  place?: {
    /** In the place of its status. */
    badge?: ReactNode;
    /** It cannot be edited right now. */
    busy?: boolean;
    /** In the place of its mark: what one click does with it. */
    quick?: ReactNode;
    /** In its far corner. */
    corner?: ReactNode;
    /** In the place of its counts. */
    row: ReactNode;
    form: Partial<ComponentProps<typeof TagEditForm>>;
    children?: ReactNode;
  };
};

export function TagCard({ tag, type, onEditing, streamInbox, place }: CardProps) {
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
        details
        {...place?.form}
        busy={place?.busy}
        badge={place?.badge}
        {...(streamInbox && { asks: t`When does a message belong here?`, fields: { stream_inbox: true } })}
        onSaved={(name) => {
          edit(false);
          place?.form.onSaved?.(name);
          streamInbox?.onSaved(name);
        }}
        onCancel={() => {
          edit(false);
          streamInbox?.onClose();
        }}
      />
    );
  }

  const editable = isTagEditable({ ...tag, id: tag.entityId });
  const descendants = subtagCount(tag, type);
  const count = itemCount(tag, type);
  return (
    <div className="tag-card" style={tagColor(tag)}>
      <h2>
        {place?.quick ?? (tag.name && <TagMark tag={tag} />)}
        {tag.name ? tag.label : t`All tags`}
        {editable && (
          <button
            className="tag-card-icon"
            aria-label={t`Edit`}
            title={t`Edit`}
            disabled={place?.busy}
            onClick={() => edit(true)}
          >
            <Pencil />
          </button>
        )}
        {place?.corner}
        {streamInbox && (
          <button className="ms-auto" aria-label={t`Close`} onClick={streamInbox.onClose}>
            <X />
          </button>
        )}
      </h2>
      {tag.name && (
        <div className="tag-name">
          <code dir="ltr">{tag.name}</code>
          {place?.badge ?? <TagStatusBadge status={tag.status} />}
        </div>
      )}
      {!place && (
        <div className="tb-counts">
          {!streamInbox && (!!descendants || !tag.items.size || type === 'tag') && (
            <span>
              {number(descendants)} {!tag.name ? t`tags` : descendants === 1 ? t`subtag` : t`subtags`}
            </span>
          )}
          {streamInbox ? (
            <span>{count === 1 ? t`1 message` : t`${number(count)} messages`}</span>
          ) : (
            type !== 'tag' && (
              <span>
                {number(count)} {count === 1 ? t`item` : t`items`}
              </span>
            )
          )}
        </div>
      )}
      {tag.description && <p dir="auto">{tag.description}</p>}
      {tag.name && !tag.items.size && tag.events > 0 && (
        <p>
          <Trans>{number(tag.events)} events observed</Trans>
        </p>
      )}
      {place && <div className="tag-card-row">{place.row}</div>}
      {place?.children}
    </div>
  );
}
