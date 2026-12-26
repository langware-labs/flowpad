/** The files an icon can be downloaded as (docs/icons.md, "An icon somebody makes"). Made in the browser. */
import type { IconDraft } from '@sdk';
import { getIconPacks, resolveIcon } from '@sdk/icons';

export const ICON_FILES = ['SVG', 'PNG', 'JPG', 'IconSpec'] as const;
export type IconFile = (typeof ICON_FILES)[number];

const PIXELS = 512;

/** `Round robot` -> `round-robot`, as the pack names it. */
export const iconSlug = (name: string): string =>
  name.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '') || 'icon';

export const svgUri = (svg: string): string => `data:image/svg+xml,${encodeURIComponent(svg)}`;

/** The icon's SVG: the drawing, or the file of an icon Flowpad has. `drawn` is it on the page, for one that is no file. */
async function svgOf(draft: IconDraft, drawn: Element | null): Promise<string> {
  if (draft.svg) return draft.svg;
  const found = resolveIcon(draft.icon, getIconPacks());
  const url = 'url' in found ? found.url : undefined;
  if (url) {
    // Not the copy an <img> left in the cache: beside another origin that one cannot be read.
    const answer = await fetch(url, { cache: 'reload' });
    if (answer.ok) return answer.text();
  }
  const svg = drawn?.querySelector('svg')?.cloneNode(true) as SVGElement | undefined;
  if (!svg) throw new Error(`no drawing for ${draft.icon}`);
  svg.removeAttribute('class');
  svg.removeAttribute('style');
  return new XMLSerializer().serializeToString(svg);
}

/** The drawing at 512 × 512. A picture has no text colour to take, so an icon of one colour comes out black. */
async function picture(svg: string, type: 'image/png' | 'image/jpeg'): Promise<Blob> {
  const root = new DOMParser().parseFromString(svg, 'image/svg+xml').documentElement;
  root.setAttribute('width', String(PIXELS));
  root.setAttribute('height', String(PIXELS));
  const image = new Image();
  image.src = svgUri(new XMLSerializer().serializeToString(root));
  await image.decode();
  const canvas = document.createElement('canvas');
  canvas.width = canvas.height = PIXELS;
  const paint = canvas.getContext('2d')!;
  if (type === 'image/jpeg') {
    paint.fillStyle = '#fff';
    paint.fillRect(0, 0, PIXELS, PIXELS);
  }
  paint.drawImage(image, 0, 0, PIXELS, PIXELS);
  return new Promise((done, fail) =>
    canvas.toBlob((blob) => (blob ? done(blob) : fail(new Error('the picture could not be made'))), type, 0.95),
  );
}

/** A pack of this one icon: unzipped into any project's `agentic-assets/icon_pack/`, it works as it is. */
async function pack(svg: string, slug: string, tintable: boolean): Promise<Blob> {
  const { default: JSZip } = await import('jszip');
  const zip = new JSZip();
  const kind = `${slug}-icon`;
  const manifest = { version: 1, kind, icons: [{ kind: slug, asset: `assets/${slug}.svg`, tintable }] };
  zip.file(`${kind}/icon_pack.json`, `${JSON.stringify(manifest, null, 2)}\n`);
  zip.file(`${kind}/assets/${slug}.svg`, svg);
  return zip.generateAsync({ type: 'blob' });
}

/** The icon as one file, with its name. */
export async function iconFile(draft: IconDraft, as: IconFile, drawn: Element | null = null): Promise<[Blob, string]> {
  const slug = iconSlug(draft.name);
  const svg = await svgOf(draft, drawn);
  if (as === 'SVG') return [new Blob([svg], { type: 'image/svg+xml' }), `${slug}.svg`];
  if (as === 'PNG') return [await picture(svg, 'image/png'), `${slug}.png`];
  if (as === 'JPG') return [await picture(svg, 'image/jpeg'), `${slug}.jpg`];
  return [await pack(svg, slug, draft.svg ? draft.tintable : /currentcolor/i.test(svg)), `${slug}-icon.zip`];
}

export async function downloadIcon(draft: IconDraft, as: IconFile, drawn: Element | null): Promise<void> {
  const [blob, name] = await iconFile(draft, as, drawn);
  const link = document.createElement('a');
  link.href = URL.createObjectURL(blob);
  link.download = name;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}
