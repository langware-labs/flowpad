import { useEffect, useMemo } from 'react';
import { posToDOMRect } from '@milkdown/prose';
import type { EditorView } from '@milkdown/prose/view';
import { toTag } from '@sdk';
import { QuickTagAt, type TypedTag } from '@src/components/tags/quick/QuickTag';
import { useTagNames } from '@src/components/tags/use-tag-names';
import { closeTagMenu, pickTag, setTagNames, wordsAt, type TagPlace } from './plugins/tag-mentions';

/**
 * Tells the document which names are tags, for as long as it is rendered, and opens the tag menu at `place`. At a `#`
 * the focus stays in the document, and `keys` takes its keys to the menu (`plugins/tag-mentions.ts`).
 */
export function TagMentionMenu({
  view,
  place,
  project,
  keys,
  onPick,
}: {
  view: EditorView;
  place: TagPlace | null;
  /** The document's. */
  project: string | null;
  keys: TypedTag['keys'];
  onPick: () => void;
}) {
  const { names, error } = useTagNames(project);
  useEffect(() => {
    if (!view.isDestroyed) setTagNames(view, names);
  }, [view, names]);

  const typed = place?.typed;
  const from = place?.from ?? 0;
  const to = typed === undefined ? (place?.to ?? 0) : from; // it stays at the `#`
  const anchor = useMemo(
    () => ({ getBoundingClientRect: () => posToDOMRect(view, from, to), contextElement: view.dom }),
    [view, from, to],
  );
  if (!place) return null;
  const words = wordsAt(view.state);
  return (
    <QuickTagAt
      anchor={anchor}
      project={project}
      usable={names ?? (error ? undefined : null)} // not to be read: better all the tags than none
      noMessageTags={!!project}
      startWith={toTag(words) ? words : ''} // words that no tag can be named are only its text
      typed={typed === undefined ? undefined : { text: typed, keys }}
      onPick={(tag) => {
        if (view.isDestroyed) return;
        onPick();
        pickTag(view, tag);
      }}
      onClose={() => {
        if (view.isDestroyed) return;
        closeTagMenu(view);
        view.focus();
      }}
    />
  );
}
