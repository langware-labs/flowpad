import { useLingui } from '@lingui/react/macro';
import { Filter } from 'lucide-react';
import { QuickTagMenu } from '@src/components/tags/quick/QuickTag';
import { TagPill, TagRemove } from '@src/components/tags/quick/TagPill';

interface Props {
  tags: string[];
  onTagsChange: (tags: string[]) => void;
}

/** The tag filter of an asset list, which can show more than one project: it picks from the tags of all of them. */
export function TagFilterBar({ tags, onTagsChange }: Props) {
  const { t } = useLingui();
  return (
    <div className="flex flex-wrap items-center gap-1" data-testid="asset-tag-filter">
      {tags.map((tag) => (
        <TagPill
          key={tag}
          name={tag}
          more={<TagRemove name={tag} onClick={() => onTagsChange(tags.filter((other) => other !== tag))} />}
        />
      ))}
      <QuickTagMenu
        everywhere
        others={tags}
        onPick={(tag) => onTagsChange([...tags, tag])}
        trigger={
          <button
            type="button"
            className="flex h-6 items-center gap-1 rounded px-1.5 text-xs text-muted-foreground hover:bg-muted hover:text-foreground"
          >
            <Filter className="size-3" />
            {t`Filter by tag`}
          </button>
        }
      />
    </div>
  );
}
