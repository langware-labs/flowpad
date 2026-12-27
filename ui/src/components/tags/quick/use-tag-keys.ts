import { useRef } from 'react';

/** A key for each tag of a thing: it stays with a tag that is changed in its place, so its open menu stays too, and
 *  goes with one that is taken off, so its buttons are never another tag's. */
export function useTagKeys(tags: string[]): number[] {
  const last = useRef({ tags: [] as string[], keys: [] as number[], next: 0 });
  if (last.current.tags !== tags) {
    const { tags: was, keys, next } = last.current;
    let made = next;
    last.current = {
      tags,
      keys: tags.map((tag, at) => {
        const before = was.indexOf(tag);
        if (before >= 0) return keys[before];
        const changed = was.length === tags.length && !tags.includes(was[at]);
        return changed ? keys[at] : made++;
      }),
      next: made,
    };
  }
  return last.current.keys;
}
