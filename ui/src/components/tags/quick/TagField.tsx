import { useMemo } from 'react';
import { useLingui } from '@lingui/react/macro';
import { useMutation } from '@tanstack/react-query';
import { X } from 'lucide-react';
import { useTags } from '@sdk/react/hooks';
import { QuickTag, type QuickTagProps } from './QuickTag';
import { TagError } from './TagError';
import { TagAdd, TagPill } from './TagPill';
import { useTagKeys } from './use-tag-keys';

/** The tags of one thing: each with its pencil and ×, and a + for one more. */
export function TagField({
  tags,
  onAdd,
  onReplace,
  onRemove,
  readOnly,
  openWhenEmpty,
  ...place
}: {
  tags: string[];
  onAdd: (tag: string) => unknown;
  onReplace: (old: string, next: string) => unknown;
  onRemove: (tag: string) => unknown;
  readOnly?: boolean;
  /** With no tags, the menu is right here instead of behind the +. */
  openWhenEmpty?: boolean;
} & Pick<QuickTagProps, 'project' | 'beforeRename' | 'onRenamed'>) {
  const { t } = useLingui();
  const known = useTags(place.project).tags;
  const colors = useMemo(() => new Map(known?.map((tag) => [tag.name, tag.color])), [known]);
  const keys = useTagKeys(tags);
  const remove = useMutation({ mutationFn: (tag: string) => Promise.resolve(onRemove(tag)) });
  if (!tags.length && openWhenEmpty && !readOnly) return <QuickTag {...place} onPick={onAdd} />;
  return (
    <div className="inline-flex max-w-full flex-wrap items-center gap-1" data-testid="tag-field">
      {tags.map((name, at) => (
        <span key={keys[at]} className="tag-room inline-flex max-w-full items-center gap-0.5">
          <TagPill
            name={name}
            color={colors.get(name)}
            quick={
              readOnly
                ? undefined
                : { ...place, others: tags.filter((tag) => tag !== name), onPick: (next) => onReplace(name, next) }
            }
          />
          {!readOnly && (
            <button
              type="button"
              aria-label={t`Remove tag ${name}`}
              onClick={() => remove.mutate(name)}
              className="rounded p-0.5 text-muted-foreground hover:bg-muted hover:text-foreground pointer-coarse:p-1.5"
            >
              <X className="size-3" />
            </button>
          )}
        </span>
      ))}
      {!readOnly && <TagAdd quick={{ ...place, others: tags, onPick: onAdd }} />}
      <TagError className="basis-full" error={remove.error} fallback={t`Could not change tags`} />
    </div>
  );
}
