import JSZip from 'jszip';
import { afterEach, expect, it, vi } from 'vitest';
import { iconFile, iconSlug } from '@src/components/icons/icon-files';

const DRAWING = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" stroke="currentColor"><path d="M4 4h16"/></svg>';
const bytes = (blob: Blob) =>
  new Promise<ArrayBuffer>((done) => {
    const reader = new FileReader();
    reader.onload = () => done(reader.result as ArrayBuffer);
    reader.readAsArrayBuffer(blob);
  });
const text = async (blob: Blob) => new TextDecoder().decode(await bytes(blob));

afterEach(() => vi.unstubAllGlobals());

it('gives the drawing as it is, and as a pack of this one icon', async () => {
  const draft = { name: 'Round robot', svg: DRAWING, icon: '', tintable: true };
  const [svg, svgName] = await iconFile(draft, 'SVG');
  expect([svgName, await text(svg)]).toEqual(['round-robot.svg', DRAWING]);

  const [zip, zipName] = await iconFile(draft, 'IconSpec');
  const files = await JSZip.loadAsync(await bytes(zip));
  expect(zipName).toBe('round-robot-icon.zip');
  expect(await files.file('round-robot-icon/assets/round-robot.svg')?.async('string')).toBe(DRAWING);
  expect(JSON.parse((await files.file('round-robot-icon/icon_pack.json')?.async('string')) ?? '')).toEqual({
    version: 1,
    kind: 'round-robot-icon',
    icons: [{ kind: 'round-robot', asset: 'assets/round-robot.svg', tintable: true }],
  });
});

it('gives an icon Flowpad has that is no file from how the page draws it', async () => {
  vi.stubGlobal('fetch', async () => ({ ok: false }));
  const card = document.createElement('div');
  card.innerHTML = '<svg class="size-9" viewBox="0 0 24 24" stroke="currentColor"><path d="M1 1"/></svg>';
  const [svg] = await iconFile({ name: 'Bot', svg: '', icon: 'Bot', tintable: true }, 'SVG', card);
  expect(await text(svg)).toContain('<path d="M1 1"');
  expect(await text(svg)).not.toContain('class=');
});

it('names a file with what the icon shows', () => {
  expect(iconSlug('  Slack & Co. ')).toBe('slack-co');
  expect(iconSlug('שלום')).toBe('icon');
});
