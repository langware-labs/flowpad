import { useState } from 'react';
import { t as tCore } from '@lingui/core/macro';
import { useLingui, Trans } from '@lingui/react/macro';
import { useMutation } from '@tanstack/react-query';
import { Pencil, X } from 'lucide-react';
import { dataManager, TypeId } from '@sdk';
import { RESERVED_TAG_ROOTS, Tag } from '@sdk/entities/tag';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { IconWithBadge } from '@src/components/graph-view/icons/IconWithBadge';
import { MakeIconButton } from '@src/components/icons/MakeIconButton';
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

/** Makes an icon for a tag. Its chat leaves this page, so the tag and its edits are saved first. */
export function MakeTagIcon({ id, dirty }: { id?: string; dirty: boolean }) {
  const { t } = useLingui();
  const blocked = id && !dirty ? undefined : t`Save the tag first`;
  return <MakeIconButton typeId={id ? new TypeId(Tag.type, id) : undefined} blocked={blocked} />;
}

export type TagDraft = Pick<TagBranch, 'title' | 'description' | 'color' | 'iconKey'>;

/** Whether the draft holds an edit that `stored` does not. */
export const draftChanged = (draft: TagDraft, stored: TagDraft) =>
  (Object.keys(draft) as (keyof TagDraft)[]).some((key) => draft[key] !== stored[key]);

export async function saveTagDetails(
  tag: Pick<TagBranch, 'name' | 'entityId'>,
  { title, description, color, iconKey }: TagDraft,
  inbox = false,
) {
  const fields = { title: title.trim() || null, description: description.trim() || null, color, icon_key: iconKey };
  // An inferred path gets a definition on first save. Otherwise preserve unrelated metadata.
  if (!tag.entityId) {
    await new Tag({ name: tag.name, ...fields, stream_inbox: inbox }).save();
    return;
  }
  const row = await Tag.getById(tag.entityId);
  if (!row) throw new Error(tCore`Tag ${tag.name} is unavailable.`);
  await dataManager.save(row.typeId, [], { ...row.toJSON(), ...fields });
}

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
  if (editing) return <TagEditor tag={tag} inbox={inbox} close={() => edit(false)} />;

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
      {tag.name && <code dir="ltr">{tag.name}</code>}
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

type FieldProps = { draft: TagDraft; onChange: (draft: TagDraft) => void; testId?: string; readOnly?: boolean };

export function TagTitle({
  draft,
  onChange,
  testId,
  readOnly,
  fallback,
  autoFocus,
}: FieldProps & { fallback: string; autoFocus?: boolean }) {
  const { t } = useLingui();
  return (
    <input
      autoFocus={autoFocus}
      aria-label={t`Title`}
      data-testid={testId}
      readOnly={readOnly}
      value={draft.title}
      placeholder={fallback}
      onChange={(e) => onChange({ ...draft, title: e.target.value })}
    />
  );
}

export function TagDescription({ draft, onChange, testId, inbox, readOnly }: FieldProps & { inbox?: boolean }) {
  const { t } = useLingui();
  const field = (
    <textarea
      rows={inbox ? 4 : 3}
      dir="auto"
      aria-label={t`Description`}
      data-testid={testId}
      readOnly={readOnly}
      placeholder={t`Description`}
      value={draft.description}
      onChange={(e) => onChange({ ...draft, description: e.target.value })}
    />
  );
  return inbox ? (
    <label>
      <Trans>When does a message belong here?</Trans>
      {field}
    </label>
  ) : (
    field
  );
}

function TagEditor({ tag, inbox, close }: Pick<CardProps, 'tag' | 'inbox'> & { close: () => void }) {
  const { t } = useLingui();
  const { title, description, color, iconKey } = tag;
  const [draft, setDraft] = useState<TagDraft>({ title, description, color, iconKey });
  const save = useMutation({
    mutationFn: () => saveTagDetails(tag, draft, !!inbox),
    onSuccess: () => {
      close();
      inbox?.onSaved(tag.name);
    },
  });
  function cancel() {
    close();
    inbox?.onClose();
  }
  return (
    <form
      className="tb-card"
      onSubmit={(e) => {
        e.preventDefault();
        if (!save.isPending) save.mutate();
      }}
      onKeyDown={(e) => {
        e.stopPropagation();
        if (e.key === 'Escape' && !save.isPending && e.currentTarget.contains(e.target as Node)) cancel();
      }}
    >
      <h2>
        <TagMark tag={draft} />
        <TagTitle autoFocus draft={draft} onChange={setDraft} fallback={tag.label} />
      </h2>
      <code dir="ltr">{tag.name}</code>
      <TagDescription draft={draft} onChange={setDraft} inbox={!!inbox} />
      {save.error && <p role="alert">{errorMessage(save.error, t`Could not save tag`)}</p>}
      <div className="tb-actions">
        <Popover>
          <PopoverTrigger>{t`Color`}</PopoverTrigger>
          <PopoverContent>
            <ColorPicker value={draft.color} onChange={(color) => setDraft({ ...draft, color })} />
          </PopoverContent>
        </Popover>
        <Popover>
          <PopoverTrigger>{t`Icon`}</PopoverTrigger>
          <PopoverContent>
            <IconGrid
              value={draft.iconKey}
              onChange={(iconKey) => setDraft({ ...draft, iconKey })}
              action={<MakeTagIcon id={tag.entityId} dirty={draftChanged(draft, tag)} />}
            />
          </PopoverContent>
        </Popover>
        <button type="submit" disabled={save.isPending}>{t`Save`}</button>
        <button type="button" disabled={save.isPending} onClick={cancel}>{t`Cancel`}</button>
      </div>
    </form>
  );
}
