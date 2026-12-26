import { useMemo } from 'react';
import { useLingui } from '@lingui/react/macro';
import { useMutation } from '@tanstack/react-query';
import { X } from 'lucide-react';
import { useTags } from '@sdk/react/hooks';
import { errorMessage } from '@src/lib/error-message';
import { QuickTag, type QuickTagProps } from './QuickTag';
import { TagAdd, TagPill } from './TagPill';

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
} & Pick<QuickTagProps, 'project' | 'root' | 'beforeRename' | 'onRenamed'>) {
  const { t } = useLingui();
  const known = useTags(place.project).tags;
  const colors = useMemo(() => new Map(known?.map((tag) => [tag.name, tag.color])), [known]);
  const remove = useMutation({ mutationFn: (tag: string) => Promise.resolve(onRemove(tag)) });
  if (!tags.length && openWhenEmpty && !readOnly) return <QuickTag {...place} onPick={onAdd} />;
  return (
    <span className="inline-flex flex-wrap items-center gap-1" data-testid="tag-field">
      {/* By place, not by name: a tag being renamed stays the same pill, with its menu open. */}
      {tags.map((name, at) => (
        <span key={at} className="tag-room inline-flex max-w-full items-center gap-0.5">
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
      {remove.error && (
        <span role="alert" className="basis-full rounded border border-destructive bg-destructive/10 px-2 py-1 text-xs">
          {errorMessage(remove.error, t`Could not change tags`)}
        </span>
      )}
    </span>
  );
}
