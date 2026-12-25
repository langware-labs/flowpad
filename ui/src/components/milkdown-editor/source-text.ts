/**
 * What the editor shows of a file's markdown, and the way back.
 *
 * HTML comments are not shown. `[[wikilinks]]`, which CommonMark does not know, become
 * ordinary links (clickable) and are written back as `[[..]]`. Code, fenced or
 * inline, reaches the editor and the file exactly as it is written.
 */

const FENCE = /^([ \t>]*)(`{3,}(?=[^`\n]*$)|~{3,})[^\n]*(?:\n[\s\S]*?^\1? {0,3}\2[`~]*[ \t]*$|[\s\S]*)/;
const LINK = /(?<!\\)\[\[[^[\]\n]+\]\]|\[[^\]\n]+\]\(\/dock\/assets\/wiki\/[^)\s]+\)/;
const INLINE_CODE = /(?<![\\`])(?<ticks>`+)(?!`)(?:(?!\n[ \t]*\n)[\s\S])*?(?<!`)\k<ticks>(?!`)/;
/**
 * What is not plain prose, whichever starts first: a comment, code, or a link (whose words may hold code). A fence
 * that is never closed runs to the end; inline code ends with its paragraph.
 */
const PIECES = new RegExp([/<!--[\s\S]*?-->/, FENCE, LINK, INLINE_CODE].map((piece) => piece.source).join('|'), 'gm');

function mapProse(md: string, prose: (text: string) => string, comment: (text: string) => string): string {
  let out = '';
  let at = 0;
  for (const { 0: piece, index } of md.matchAll(PIECES)) {
    const kept = piece.startsWith('<!--') ? comment(piece) : piece.startsWith('[') ? prose(piece) : piece;
    out += prose(md.slice(at, index)) + kept;
    at = index + piece.length;
  }
  return out + prose(md.slice(at));
}

const WIKI_HREF = '/dock/assets/wiki/';
/** The link the editor holds for `[[name]]`, and the name back from one. */
export const wikiHref = (name: string): string => WIKI_HREF + encodeURIComponent(name);
export function wikiNameOf(href: string): string | null {
  const name = href.startsWith(WIKI_HREF) ? href.slice(WIKI_HREF.length) : '';
  try {
    return (!/[#?]/.test(name) && decodeURIComponent(name)) || null;
  } catch {
    return null; // a hand-written address
  }
}

const _WIKILINK_DISPLAY_RE = /(?<!\\)\[\[([^[\]\n|#^]+)(?:\|([^[\]\n]+))?\]\]/g;
const _DOCK_WIKI_HREF_RE = /\[([^\]\n]+)\]\(\/dock\/assets\/wiki\/([^)\s#]+)\)/g;

function wikilinksToMdLinks(md: string): string {
  return md.replace(_WIKILINK_DISPLAY_RE, (_match, target: string, alias: string | undefined) => {
    const t = target.trim();
    const display = (alias ?? t).trim();
    return `[${display}](${wikiHref(t)})`;
  });
}

/** How many times `text` is `name` and nothing else: two links to one name that touch are one run of text in the editor. */
export function timesNamed(text: string, name: string): number {
  const times = text.length / name.length;
  return Number.isInteger(times) && text === name.repeat(times) ? times : 0;
}

function mdLinksToWikilinks(md: string): string {
  return md.replace(_DOCK_WIKI_HREF_RE, (_match, text: string, encoded: string) => {
    const target = decodeURIComponent(encoded);
    // The editor writes punctuation escaped (`my\_page`): that is still the name.
    const times = timesNamed(text.replace(/\\([!-/:-@[-`{-~])/g, '$1'), target);
    if (times) return `[[${target}]]`.repeat(times);
    return `[[${target}|${text.replace(/(?<=\w)\\_(?=\w)/g, '_')}]]`;
  });
}

/** The file's markdown as the editor parses it. */
export const toDisplay = (md: string): string => mapProse(md, wikilinksToMdLinks, () => '');

/** The editor's markdown as the file holds it. */
export const toSource = (md: string): string => mapProse(md, mdLinksToWikilinks, (comment) => comment);
