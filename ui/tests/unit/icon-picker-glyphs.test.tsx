/** Every icon the picker's search offers draws its own glyph, not the unknown-icon document. */
import { describe, expect, it } from 'vitest';
import { bundleIcon, loadIconPacks, resolveIcon, getIconPacks } from '@sdk/icons';
import { getLucideIconNames } from '@src/lib/lucide-by-name';
import * as lucideIcons from 'lucide-react';

describe('icon picker glyphs', () => {
  it('draws every offered name, though the backend has files for only a few', () => {
    loadIconPacks([{ kind: 'lucide', base: 'icons/lucide/assets', icons: [], served: ['file-text'] }]);

    const wrong = getLucideIconNames().filter((name) => {
      const res = resolveIcon(name, getIconPacks());
      return res.kind !== 'bundle' || bundleIcon(res.name) !== (lucideIcons as Record<string, unknown>)[name];
    });
    expect(wrong).toEqual([]);

    // No file, so no URL to 404 on; and a typo is still nothing.
    expect(resolveIcon('ArrowLeft', getIconPacks())).toMatchObject({ kind: 'bundle', url: undefined });
    expect(resolveIcon('ArrowLeftt', getIconPacks()).kind).toBe('none');
  });
});
