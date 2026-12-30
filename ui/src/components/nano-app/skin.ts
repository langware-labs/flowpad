import type { NanoSkin } from '@sdk/apps/nano-protocol';

/** The colour tokens a locked app may use, by name: `hsl(var(--card))`, as the app itself writes them. */
const TOKENS = [
  'background', 'foreground', 'card', 'card-foreground', 'popover', 'popover-foreground',
  'primary', 'primary-foreground', 'primary-text', 'secondary', 'secondary-foreground',
  'muted', 'muted-foreground', 'accent', 'accent-foreground',
  'destructive', 'destructive-foreground', 'destructive-text', 'border', 'input', 'ring', 'radius',
  'tone-good', 'tone-warn', 'tone-bad', 'tone-info',
].map((name) => `--${name}`);

/** The look of this window now, as its own page draws it. */
export function hostSkin(): NanoSkin {
  const root = document.documentElement;
  const drawn = getComputedStyle(root);
  return {
    theme: root.classList.contains('dark') ? 'dark' : 'light',
    dir: root.dir === 'rtl' ? 'rtl' : 'ltr',
    tokens: Object.fromEntries(TOKENS.map((name) => [name, drawn.getPropertyValue(name).trim()] as const).filter(([, v]) => v)),
  };
}

/**
 * The two tokens the app brands at RUNTIME rather than in its stylesheet:
 * `useColorPalette` writes them inline on `<html>` from the site config, so the
 * generated `/sdk/flowpad.css` cannot carry them and a white-labelled deployment
 * would show its brand everywhere except inside its own apps.
 *
 * Read live rather than cached — the palette is applied by an effect, so any
 * value captured during a first render is empty.
 */
export function hostBrand(): { primary: string; primaryInk: string } {
  if (typeof document === 'undefined') return { primary: '', primaryInk: '' };
  const root = document.documentElement.style;
  return {
    primary: root.getPropertyValue('--primary').trim(),
    primaryInk: root.getPropertyValue('--primary-foreground').trim(),
  };
}

const heard = new Set<() => void>();
let watch: MutationObserver | null = null;

/** Hear every change of that look. Theme, palette, view mode and language are all written on `<html>`, each by its
 *  own provider and AFTER the components below it, so the page is watched and not the providers. One watcher for
 *  every frame, and it speaks only when what a frame wears moved: `<html>` is written for much else. */
export function onHostSkin(changed: () => void): () => void {
  const look = () => JSON.stringify([hostSkin(), hostBrand()]);
  if (!watch) {
    let worn = look();
    watch = new MutationObserver(() => {
      const now = look();
      if (now === worn) return;
      worn = now;
      heard.forEach((tell) => tell());
    });
    watch.observe(document.documentElement, { attributeFilter: ['class', 'style', 'dir', 'data-view'] });
  }
  heard.add(changed);
  return () => {
    heard.delete(changed);
    if (heard.size) return;
    watch?.disconnect();
    watch = null;
  };
}
