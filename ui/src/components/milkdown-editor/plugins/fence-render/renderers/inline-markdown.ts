/** `code` (any number of backticks), **bold** or *italic*; code inside bold or italic is drawn too. */
const SPAN = /(?<!`)(`+)(?!`)([\s\S]+?)(?<!`)\1(?!`)|(?<!\*)(\*\*?)(?![\s*])(?:`[^`]*`|[^*`])+(?<!\s)\3(?!\*)/g;

function mark(text: string): HTMLElement {
  const node = document.createElement('span');
  node.hidden = true;
  node.textContent = text;
  return node;
}

/**
 * Draw one sentence into `node` with its bold, italic and code formatted. Everything else stays as typed.
 * The marks are hidden, not dropped: `node.textContent` is always `text`, and so is a caret's place in it.
 */
export function drawInline<T extends HTMLElement>(node: T, text: string): T {
  node.replaceChildren();
  let at = 0;
  for (const found of text.matchAll(SPAN)) {
    const [all, ticks, code, stars] = found;
    const span = document.createElement(ticks ? 'code' : stars === '**' ? 'strong' : 'em');
    // `` `a` ``: the space that keeps code apart from its marks belongs to the marks.
    const padded = code?.startsWith(' ') && code.endsWith(' ') && code.trim();
    const edge = (ticks ?? stars).length + (padded ? 1 : 0);
    const inner = all.slice(edge, -edge);
    if (ticks) span.textContent = inner;
    else drawInline(span, inner);
    node.append(text.slice(at, found.index), mark(all.slice(0, edge)), span, mark(all.slice(-edge)));
    at = found.index + all.length;
  }
  node.append(text.slice(at));
  return node;
}
