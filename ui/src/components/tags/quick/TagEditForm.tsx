import { useState } from 'react';
import { Plural, Trans, useLingui } from '@lingui/react/macro';
import { useMutation, useQuery } from '@tanstack/react-query';
import { toTag, TypeId } from '@sdk';
import { Tag, type TagStatus } from '@sdk/entities/tag';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { IconWithBadge } from '@src/components/graph-view/icons/IconWithBadge';
import { MakeIconButton } from '@src/components/icons/MakeIconButton';
import { ColorPicker } from '@src/components/ui/color-picker';
import { IconGrid } from '@src/components/ui/icon-picker';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { errorMessage } from '@src/lib/error-message';
import { lucideByName } from '@src/lib/lucide-by-name';
import { TagStatusBadge } from './TagStatusBadge';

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

/** `project` is the one the name is written in. */
export async function saveTagDetails(
  tag: { name: string; entityId?: string | null },
  { title, description, color, iconKey, status }: TagDraft,
  { project, streamInbox }: { project?: string | null; streamInbox?: boolean } = {},
) {
  // With no project, a bare name may show a project's own definition: its row knows the full name.
  const row = !project && tag.entityId ? await Tag.getById(tag.entityId) : null;
  const fields = {
    title: title.trim() || null,
    description: description.trim() || null,
    color,
    icon_key: iconKey,
    ...(status && { status }),
    ...(streamInbox && { stream_inbox: true }),
  };
  await Tag.edit(row?.name ?? tag.name, fields, project);
}

export function TagMark({ tag }: { tag: Pick<TagDraft, 'color' | 'iconKey'> }) {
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

export function TagDescription({
  draft,
  onChange,
  testId,
  streamInbox,
  readOnly,
}: FieldProps & { streamInbox?: boolean }) {
  const { t } = useLingui();
  const field = (
    <textarea
      rows={streamInbox ? 4 : 3}
      dir="auto"
      aria-label={t`Description`}
      data-testid={testId}
      readOnly={readOnly}
      placeholder={t`Description`}
      value={draft.description}
      onChange={(e) => onChange({ ...draft, description: e.target.value })}
    />
  );
  return streamInbox ? (
    <label>
      <Trans>When does a message belong here?</Trans>
      {field}
    </label>
  ) : (
    field
  );
}

/** What a tag says about itself, to change it. With `rename` its name too, everywhere it is used. */
export function TagEditForm({
  tag,
  project,
  streamInbox,
  rename,
  onSaved,
  onCancel,
}: {
  tag: TagDraft & { name: string; entityId?: string | null };
  /** The project the name is written in. */
  project?: string | null;
  streamInbox?: boolean;
  /** The name can change. `before` runs first: what this place holds and has not saved yet. */
  rename?: { before?: () => Promise<unknown> };
  onSaved: (name: string) => void;
  onCancel: () => void;
}) {
  const { t } = useLingui();
  const { name, entityId, title, description, color, iconKey, status } = tag;
  const at = name.lastIndexOf('.') + 1;
  const [path, last] = [name.slice(0, at), name.slice(at)];
  const [draft, setDraft] = useState<TagDraft>({ title, description, color, iconKey, status });
  const [typed, setTyped] = useState(last);
  const part = toTag(typed);
  const renamed = part !== last;
  const usage = useQuery({
    queryKey: ['tags', 'usage', project ?? '', name],
    queryFn: () => Tag.usage(name, project),
    enabled: renamed,
    staleTime: 0,
    retry: false,
  });
  const save = useMutation({
    mutationFn: async () => {
      const next = path + part;
      if (renamed) {
        await rename?.before?.();
        const { failed } = await Tag.rename(name, next, project);
        if (failed.length) {
          const files = failed.map((file) => `${file.path}: ${file.reason}`).join('\n');
          throw new Error(t`Not changed yet. Save again to finish:` + `\n${files}`);
        }
      }
      await saveTagDetails({ name: next, entityId: renamed ? null : entityId }, draft, { project, streamInbox });
      return next;
    },
    onSuccess: onSaved,
  });
  return (
    <form
      className="tb-card"
      data-testid="tag-edit"
      onSubmit={(e) => {
        e.preventDefault();
        if (part && !save.isPending) save.mutate();
      }}
      onKeyDown={(e) => {
        e.stopPropagation();
        if (e.key === 'Escape' && !save.isPending && e.currentTarget.contains(e.target as Node)) onCancel();
      }}
    >
      <h2>
        <TagMark tag={draft} />
        <TagTitle autoFocus draft={draft} onChange={setDraft} fallback={last} />
      </h2>
      <div className="tag-name">
        {rename ? (
          <span dir="ltr">
            {path && <code title={path}>{path}</code>}
            <input
              aria-label={t`Name`}
              data-testid="tag-edit-name"
              value={typed}
              onChange={(e) => setTyped(e.target.value)}
            />
          </span>
        ) : (
          <code dir="ltr">{name}</code>
        )}
        <TagStatusBadge status={draft.status} onChange={(next) => setDraft({ ...draft, status: next })} />
      </div>
      {renamed && !!usage.data?.count && (
        <p data-testid="tag-edit-places">
          <Plural value={usage.data.count} one="Renames it in # place" other="Renames it in # places" />
        </p>
      )}
      <TagDescription draft={draft} onChange={setDraft} streamInbox={streamInbox} />
      {save.error && <p role="alert">{errorMessage(save.error, t`Could not save tag`)}</p>}
      <div className="tb-actions">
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
        <button type="submit" disabled={save.isPending || !part}>{t`Save`}</button>
        <button type="button" disabled={save.isPending} onClick={onCancel}>{t`Cancel`}</button>
      </div>
    </form>
  );
}
