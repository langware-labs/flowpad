import { useState, type CSSProperties, type ReactNode } from 'react';
import { t as say } from '@lingui/core/macro';
import { Plural, useLingui } from '@lingui/react/macro';
import { useMutation, useQuery } from '@tanstack/react-query';
import { toTag, TypeId } from '@sdk';
import { Tag, type TagFields, type TagStatus } from '@sdk/entities/tag';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { IconWithBadge } from '@src/components/graph-view/icons/IconWithBadge';
import { MakeIconButton } from '@src/components/icons/MakeIconButton';
import { ColorPicker } from '@src/components/ui/color-picker';
import { IconGrid } from '@src/components/ui/icon-picker';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { lucideByName } from '@src/lib/lucide-by-name';
import { TagError } from './TagError';
import { TagStatusBadge } from './TagStatusBadge';
import './quick-tag.css';

/** What a tag says about itself, while it is edited. */
export interface TagDraft {
  title: string;
  description: string;
  color: string | null;
  iconKey: string | null;
  status: TagStatus | null;
}

/** Whether the draft holds an edit that `stored` does not. */
export const draftChanged = (draft: TagDraft, stored: TagDraft) =>
  (Object.keys(draft) as (keyof TagDraft)[]).some((key) => draft[key] !== stored[key]);

/** What the draft says, as a tag's fields. */
export const tagFields = ({ title, description, color, iconKey }: TagDraft) => ({
  title: title.trim() || null,
  description: description.trim() || null,
  color,
  icon_key: iconKey,
});

/** `project` is the one the name is written in; `fields`, what the place it is edited in says too. */
export const saveTagDetails = (
  name: string,
  draft: TagDraft,
  { project, fields }: { project?: string | null; fields?: TagFields } = {},
) => Tag.edit(name, { ...tagFields(draft), ...(draft.status && { status: draft.status }), ...fields }, project);

/** Rename a tag everywhere. Throws with the files that could not be changed: the same rename again finishes them. */
export async function renameTag(name: string, next: string, project?: string | null) {
  const { failed } = await Tag.rename(name, next, project);
  if (!failed.length) return;
  const files = failed.map((file) => `${file.path}: ${file.reason}`).join('\n');
  throw new Error(say`Not changed yet. Try again to finish:` + `\n${files}`);
}

/** For a stylesheet: the tag's color, as `--tag-color`. */
export const tagColor = ({ color }: Pick<TagDraft, 'color'>) =>
  ({ '--tag-color': color ?? undefined }) as CSSProperties;

export function TagMark({ tag }: { tag: Pick<TagDraft, 'color' | 'iconKey'> }) {
  return (
    <span className="tag-mark" style={{ color: tag.color ?? undefined }}>
      <IconWithBadge
        Base={iconForType('tag')}
        Badge={tag.iconKey ? lucideByName(tag.iconKey) : null}
        badgeClassName="tag-mark-badge"
      />
    </span>
  );
}

/** Makes an icon for a tag. Its chat leaves this page, so the tag and its edits are saved first. */
export function MakeTagIcon({ id, dirty }: { id?: string | null; dirty: boolean }) {
  const { t } = useLingui();
  const blocked = id && !dirty ? undefined : t`Save the tag first`;
  return <MakeIconButton typeId={id ? new TypeId(Tag.type, id) : undefined} blocked={blocked} />;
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

/** `asks` is the question the description answers, where this place has one. */
export function TagDescription({ draft, onChange, testId, asks, readOnly }: FieldProps & { asks?: string }) {
  const { t } = useLingui();
  const field = (
    <textarea
      rows={asks ? 4 : 3}
      dir="auto"
      aria-label={t`Description`}
      data-testid={testId}
      readOnly={readOnly}
      placeholder={t`Description`}
      value={draft.description}
      onChange={(e) => onChange({ ...draft, description: e.target.value })}
    />
  );
  return asks ? (
    <label>
      {asks}
      {field}
    </label>
  ) : (
    field
  );
}

/** How many places a new name for this tag changes. */
export function RenamePlaces({ name, project }: { name: string; project?: string | null }) {
  const { data } = useQuery({
    queryKey: ['tags', 'usage', project ?? '', name],
    queryFn: () => Tag.usage(name, project),
    staleTime: 0,
    retry: false,
  });
  if (!data?.count) return null;
  return (
    <p data-testid="tag-edit-places">
      <Plural value={data.count} one="Renames it in # place" other="Renames it in # places" />
    </p>
  );
}

/** A tag, to change it: its name first. With `rename` the name can change, everywhere it is used. */
export function TagEditForm({
  tag,
  project,
  asks,
  fields,
  rename,
  details,
  refuse,
  badge,
  unsaved,
  busy,
  onSaved,
  onCancel,
}: {
  /** `full` is its whole name, where `name` is shown without its project's. */
  tag: TagDraft & { name: string; full?: string; entityId?: string | null };
  /** The project the name is written in. */
  project?: string | null;
  asks?: string;
  /** Saved with the form: what a tag made in this place is. */
  fields?: TagFields;
  /** The name can change. `before` runs first: what this place holds and has not saved yet. */
  rename?: { before?: () => Promise<unknown> };
  /** The title and the description are edited here too: both are optional, so a quick edit leaves them out. */
  details?: boolean;
  /** Why the tag cannot be called this, where the place knows before the save. */
  refuse?: (name: string) => string | undefined;
  /** In the place of its status. */
  badge?: ReactNode;
  /** The tag is not one yet: where its edits are kept. */
  unsaved?: (name: string, draft: TagDraft) => Promise<unknown>;
  /** The place is changing its tags: nothing is saved until it is done. */
  busy?: boolean;
  onSaved: (name: string) => void;
  onCancel: () => void;
}) {
  const { t } = useLingui();
  const { name, full = name, entityId, title, description, color, iconKey, status } = tag;
  const at = name.lastIndexOf('.') + 1;
  const [path, last] = [name.slice(0, at), name.slice(at)];
  const [draft, setDraft] = useState<TagDraft>({ title, description, color, iconKey, status });
  const [typed, setTyped] = useState(last);
  const part = toTag(typed);
  const renamed = part !== last;
  const refused = renamed && part ? refuse?.(path + part) : undefined;
  const save = useMutation({
    mutationFn: async () => {
      const next = path + part;
      if (unsaved) {
        await unsaved(next, draft);
        return next;
      }
      if (renamed) {
        await rename?.before?.();
        await renameTag(name, next, project);
      }
      await saveTagDetails(renamed ? next : full, draft, { project, fields });
      return next;
    },
    onSuccess: onSaved,
  });
  const canSave = !!part && !refused && !busy && !save.isPending;
  return (
    <form
      className="tag-card"
      style={tagColor(draft)}
      data-testid="tag-edit"
      onSubmit={(e) => {
        e.preventDefault();
        if (canSave) save.mutate();
      }}
      onKeyDown={(e) => {
        e.stopPropagation();
        if (e.key === 'Escape' && !save.isPending && e.currentTarget.contains(e.target as Node)) onCancel();
      }}
    >
      {/* An h2: the Tag Browser draws its lines to the card's heading (TagBrowserMap). */}
      <h2 className="tag-name">
        <TagMark tag={draft} />
        {rename ? (
          <span dir="ltr">
            {path && <code title={path}>{path}</code>}
            <input
              autoFocus
              aria-label={t`Name`}
              data-testid="tag-edit-name"
              value={typed}
              onChange={(e) => setTyped(e.target.value)}
            />
          </span>
        ) : (
          <code dir="ltr">{name}</code>
        )}
        {badge ?? <TagStatusBadge status={draft.status} onChange={(next) => setDraft({ ...draft, status: next })} />}
      </h2>
      {renamed && !refused && <RenamePlaces name={name} project={project} />}
      {details && (
        <>
          <TagTitle autoFocus draft={draft} onChange={setDraft} fallback={last} />
          <TagDescription draft={draft} onChange={setDraft} asks={asks} />
        </>
      )}
      <TagError error={refused ?? save.error} fallback={t`Could not save tag`} />
      <div className="tag-card-actions">
        <Popover>
          <PopoverTrigger>{t`Color`}</PopoverTrigger>
          <PopoverContent>
            <ColorPicker value={draft.color} onChange={(next) => setDraft({ ...draft, color: next })} />
          </PopoverContent>
        </Popover>
        <Popover>
          <PopoverTrigger>{t`Icon`}</PopoverTrigger>
          <PopoverContent>
            <IconGrid
              value={draft.iconKey}
              onChange={(next) => setDraft({ ...draft, iconKey: next })}
              action={<MakeTagIcon id={entityId} dirty={renamed || draftChanged(draft, tag)} />}
            />
          </PopoverContent>
        </Popover>
        <button type="submit" disabled={!canSave}>{t`Save`}</button>
        <button type="button" disabled={save.isPending} onClick={onCancel}>{t`Cancel`}</button>
      </div>
    </form>
  );
}
