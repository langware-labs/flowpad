/**
 * What the editor shows of a file's markdown, and the way back.
 *
 * HTML comments are not shown. `[[wikilinks]]`, which CommonMark does not know, become
 * ordinary links (clickable) and are written back as `[[..]]`. Code is neither: a fenced
 * block reaches the editor and the file exactly as it is written.
 */

/** A comment or a fenced code block, whichever starts first. A fence that is never closed runs to the end. */
const COMMENT_OR_FENCE =
  /<!--[\s\S]*?-->|^([ \t>]*)(`{3,}(?=[^`\n]*$)|~{3,})[^\n]*(?:\n[\s\S]*?^\1? {0,3}\2[`~]*[ \t]*$|[\s\S]*)/gm;

function mapProse(md: string, prose: (text: string) => string, comment: (text: string) => string): string {
  let out = '';
  let at = 0;
  for (const found of md.matchAll(COMMENT_OR_FENCE)) {
    out += prose(md.slice(at, found.index)) + (found[0].startsWith('<!--') ? comment(found[0]) : found[0]);
    at = found.index + found[0].length;
  }
  return out + prose(md.slice(at));
}

const _WIKILINK_DISPLAY_RE = /(?<!\\)\[\[([^[\]\n|#^]+)(?:\|([^[\]\n]+))?\]\]/g;
const _DOCK_WIKI_HREF_RE = /\[([^\]\n]+)\]\(\/dock\/assets\/wiki\/([^)\s#]+)\)/g;

function wikilinksToMdLinks(md: string): string {
  return md.replace(_WIKILINK_DISPLAY_RE, (_match, target: string, alias: string | undefined) => {
    const t = target.trim();
    const display = (alias ?? t).trim();
    return `[${display}](/dock/assets/wiki/${encodeURIComponent(t)})`;
  });
}

function mdLinksToWikilinks(md: string): string {
  return md.replace(_DOCK_WIKI_HREF_RE, (_match, text: string, encoded: string) => {
    const target = decodeURIComponent(encoded);
    if (text === target) return `[[${target}]]`;
    return `[[${target}|${text}]]`;
  });
}

/** The file's markdown as the editor parses it. */
export const toDisplay = (md: string): string => mapProse(md, wikilinksToMdLinks, () => '');

/** The editor's markdown as the file holds it. */
export const toSource = (md: string): string => mapProse(md, mdLinksToWikilinks, (comment) => comment);
