/**
 * The comments of a .docx, read from and written into the file's own bytes — the same parts
 * Word uses (`comments.xml`, `commentsExtended.xml`, range markers in the document), so a
 * comment made here is a comment in Word and the other way round.
 *
 * The editor library shows comments only through its paid package; its free core carries them
 * through a save untouched. So the panel reads the threads from the bytes a save produces, and
 * an action rewrites those bytes, which the editor takes back as one undoable step.
 */
import JSZip from 'jszip';

const W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main';
const W14 = 'http://schemas.microsoft.com/office/word/2010/wordml';
const W15 = 'http://schemas.microsoft.com/office/word/2012/wordml';
const XML = 'http://www.w3.org/XML/1998/namespace';
const PKG_RELS = 'http://schemas.openxmlformats.org/package/2006/relationships';
const PKG_TYPES = 'http://schemas.openxmlformats.org/package/2006/content-types';
const OFFICE_REL = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships';
const COMMENTS = {
  file: 'comments.xml',
  rel: `${OFFICE_REL}/comments`,
  type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.comments+xml',
  xml: `<w:comments xmlns:w="${W}" xmlns:w14="${W14}"/>`,
};
const COMMENTS_EX = {
  file: 'commentsExtended.xml',
  rel: 'http://schemas.microsoft.com/office/2011/relationships/commentsExtended',
  type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.commentsExtended+xml',
  xml: `<w15:commentsEx xmlns:w15="${W15}"/>`,
};

export interface DocxComment {
  id: string;
  author: string;
  /** ISO date as the file has it, or null. */
  date: string | null;
  text: string;
}

/** A stretch of one paragraph, in the editor's own addressing (`blockId`, UTF-16 offsets). */
export interface TextRange {
  blockId: string;
  start: number;
  length: number;
}

export interface DocxThread extends DocxComment {
  resolved: boolean;
  replies: DocxComment[];
  /** The commented text, one entry per paragraph. Empty when it is no longer in the document. */
  ranges: TextRange[];
  quote: string;
}

export interface DocxReview {
  threads: DocxThread[];
  /** Tracked insertions or deletions, which only Word can accept or reject. */
  hasTrackedChanges: boolean;
}

/** A paragraph as the editor lists it (`editor.getParagraphs()`). */
export interface EditorParagraph {
  blockId: string;
  text: string;
}

export interface TextPoint {
  blockId: string;
  offset: number;
}

export type CommentAction =
  | { kind: 'add'; from: TextPoint; to: TextPoint; text: string; author: string }
  | { kind: 'reply'; threadId: string; text: string; author: string }
  | { kind: 'resolve'; threadId: string; resolved: boolean }
  | { kind: 'delete'; threadId: string };

// ---------------------------------------------------------------- package

interface Part {
  path: string;
  doc: Document;
}

interface Package {
  zip: JSZip;
  documentPath: string;
  document: Document;
  comments: Part | null;
  commentsEx: Part | null;
  /** The rows of `commentsExtended.xml` by paragraph id. */
  exByPara: Map<string, Element>;
}

function parseXml(text: string): Document {
  const doc = new DOMParser().parseFromString(text, 'application/xml');
  if (doc.getElementsByTagName('parsererror').length) throw new Error('Unreadable XML in the document');
  return doc;
}

async function readPart(zip: JSZip, path: string): Promise<Document | null> {
  const file = zip.file(path);
  return file ? parseXml(await file.async('string')) : null;
}

function relsPathOf(part: string): string {
  const slash = part.lastIndexOf('/');
  return `${part.slice(0, slash + 1)}_rels/${part.slice(slash + 1)}.rels`;
}

function targetOf(rels: Document | null, type: string, base: string): string | null {
  const rel = Array.from(rels?.getElementsByTagNameNS(PKG_RELS, 'Relationship') ?? []).find(
    // Strict files name the same relationship under another host.
    (r) =>
      r.getAttribute('Type') === type || r.getAttribute('Type')?.endsWith(`/relationships/${type.split('/').pop()}`),
  );
  const target = rel?.getAttribute('Target');
  if (!target) return null;
  return target.startsWith('/') ? target.slice(1) : new URL(target, `file:///${base}`).pathname.slice(1);
}

async function openPackage(bytes: ArrayBuffer | Uint8Array): Promise<Package> {
  const zip = await JSZip.loadAsync(bytes);
  const documentPath =
    targetOf(await readPart(zip, '_rels/.rels'), `${OFFICE_REL}/officeDocument`, '') ?? 'word/document.xml';
  const document = await readPart(zip, documentPath);
  if (!document) throw new Error('The file has no document part');
  const rels = await readPart(zip, relsPathOf(documentPath));
  const partOf = async (rel: string): Promise<Part | null> => {
    const path = targetOf(rels, rel, documentPath);
    const doc = path && (await readPart(zip, path));
    return path && doc ? { path, doc } : null;
  };
  const comments = await partOf(COMMENTS.rel);
  const commentsEx = await partOf(COMMENTS_EX.rel);
  const exByPara = new Map<string, Element>();
  for (const ex of Array.from(commentsEx?.doc.getElementsByTagNameNS(W15, 'commentEx') ?? [])) {
    const paraId = ex.getAttributeNS(W15, 'paraId');
    if (paraId && !exByPara.has(paraId)) exByPara.set(paraId, ex);
  }
  return { zip, documentPath, document, comments, commentsEx, exByPara };
}

/** Add a part the file does not have yet: its content type and its relationship. */
async function createPart(pkg: Package, part: typeof COMMENTS): Promise<Part> {
  const path = pkg.documentPath.replace(/[^/]*$/, part.file);
  const types = await readPart(pkg.zip, '[Content_Types].xml');
  if (!types) throw new Error('The file has no content types');
  const override = types.createElementNS(PKG_TYPES, 'Override');
  override.setAttribute('PartName', `/${path}`);
  override.setAttribute('ContentType', part.type);
  types.documentElement.appendChild(override);
  writePart(pkg.zip, '[Content_Types].xml', types);

  const relsPath = relsPathOf(pkg.documentPath);
  const rels = (await readPart(pkg.zip, relsPath)) ?? parseXml(`<Relationships xmlns="${PKG_RELS}"/>`);
  const used = new Set(Array.from(rels.documentElement.children, (r) => r.getAttribute('Id')));
  let n = 1;
  while (used.has(`rId${n}`)) n += 1;
  const rel = rels.createElementNS(PKG_RELS, 'Relationship');
  rel.setAttribute('Id', `rId${n}`);
  rel.setAttribute('Type', part.rel);
  rel.setAttribute('Target', part.file);
  rels.documentElement.appendChild(rel);
  writePart(pkg.zip, relsPath, rels);
  return { path, doc: parseXml(part.xml) };
}

function writePart(zip: JSZip, path: string, doc: Document): void {
  const xml = new XMLSerializer().serializeToString(doc).replace(/^<\?xml[^>]*\?>\s*/, '');
  zip.file(path, `<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n${xml}`);
}

// ---------------------------------------------------------------- paragraphs

const isW = (node: Element, name: string) => node.localName === name && node.namespaceURI === W;
const wAttr = (node: Element, name: string) => node.getAttributeNS(W, name);

/** The run content that takes no room in the editor's text. Anything else is one object. */
const NO_TEXT = new Set([
  'rPr',
  'instrText',
  'delInstrText',
  'fldChar',
  'lastRenderedPageBreak',
  'commentReference',
  'annotationRef',
  'footnoteRef',
  'endnoteRef',
  'separator',
  'continuationSeparator',
]);
const ONE_CHAR: Record<string, string> = {
  tab: '\t',
  ptab: '\t',
  br: '\n',
  cr: '\n',
  noBreakHyphen: '\u001e',
  softHyphen: '\u001f',
};
const OBJECT = '\ufffc';

/** A piece of a paragraph's text: a `w:t`, or something that counts as one character. */
interface Atom {
  /** First and last element at run level (they differ only for a field, which spans runs). */
  first: Element;
  last: Element;
  /** The run child holding it, when it can be split off inside its run. */
  node: Element | null;
  start: number;
  text: string;
}

interface Marker {
  id: string;
  kind: 'start' | 'end' | 'reference';
  offset: number;
}

interface Paragraph {
  element: Element;
  text: string;
  atoms: Atom[];
  markers: Marker[];
}

function readParagraph(element: Element): Paragraph {
  const out: Paragraph = { element, text: '', atoms: [], markers: [] };
  let field: { first: Element; depth: number } | null = null;
  const push = (atom: Omit<Atom, 'start'>) => {
    out.atoms.push({ ...atom, start: out.text.length });
    out.text += atom.text;
  };
  const mark = (node: Element, kind: Marker['kind']) => {
    out.markers.push({ id: wAttr(node, 'id') ?? '', kind, offset: out.text.length });
  };
  const walk = (parent: Element) => {
    for (const node of Array.from(parent.children)) {
      if (isW(node, 'commentRangeStart')) mark(node, 'start');
      else if (isW(node, 'commentRangeEnd')) mark(node, 'end');
      else if (isW(node, 'fldSimple')) {
        if (!field) push({ first: node, last: node, node: null, text: OBJECT });
      } else if (isW(node, 'r')) {
        for (const child of Array.from(node.children)) {
          if (isW(child, 'fldChar')) {
            const type = wAttr(child, 'fldCharType');
            if (type === 'begin') field = field ? { ...field, depth: field.depth + 1 } : { first: node, depth: 1 };
            else if (type === 'end' && field) {
              field = { ...field, depth: field.depth - 1 };
              if (field.depth === 0) {
                push({ first: field.first, last: node, node: null, text: OBJECT });
                field = null;
              }
            }
          } else if (isW(child, 'commentReference')) mark(child, 'reference');
          else if (field || (child.namespaceURI === W && NO_TEXT.has(child.localName))) continue;
          else if (isW(child, 't') || isW(child, 'delText')) {
            if (child.textContent) push({ first: node, last: node, node: child, text: child.textContent });
          } else
            push({
              first: node,
              last: node,
              node: child,
              text: (child.namespaceURI === W && ONE_CHAR[child.localName]) || OBJECT,
            });
        }
      } else if (!isW(node, 'pPr')) walk(node);
    }
  };
  walk(element);
  return out;
}

/** The body's paragraphs in order. The ones inside a drawing's text box are left out. */
function readParagraphs(document: Document): Paragraph[] {
  const out: Paragraph[] = [];
  const pendingStarts: Marker[] = [];
  const walk = (parent: Element) => {
    for (const node of Array.from(parent.children)) {
      if (isW(node, 'p')) {
        const paragraph = readParagraph(node);
        paragraph.markers.unshift(...pendingStarts.splice(0));
        out.push(paragraph);
      } else if (isW(node, 'commentRangeStart')) {
        // Between paragraphs: a range starts at the next one, and ends at the one before.
        pendingStarts.push({ id: wAttr(node, 'id') ?? '', kind: 'start', offset: 0 });
      } else if (isW(node, 'commentRangeEnd')) {
        const last = out.at(-1);
        last?.markers.push({ id: wAttr(node, 'id') ?? '', kind: 'end', offset: last.text.length });
      } else walk(node);
    }
  };
  walk(document.documentElement);
  return out;
}

/** An object reads differently in the file and in the editor (a symbol, a picture): compare without them. */
const comparable = (text: string) => text.replace(/[^\p{L}\p{N}\p{P}]/gu, '');

/**
 * Pair the file's paragraphs with the editor's. Both are in document order, but the editor also
 * lists headers, notes and text boxes: walk them together and match on the text.
 */
function pairParagraphs(
  paragraphs: Paragraph[],
  listed: readonly EditorParagraph[],
  documentPath: string,
): (EditorParagraph | null)[] {
  const body = listed.filter((p) => p.blockId.startsWith(`/${documentPath}#`));
  const texts = body.map((p) => comparable(p.text));
  let next = 0;
  const at = paragraphs.map((paragraph) => {
    const found = texts.indexOf(comparable(paragraph.text), next);
    // Far ahead is a coincidence, not the same paragraph.
    if (found < 0 || found - next > 50) return -1;
    next = found + 1;
    return found;
  });
  // One that reads differently on the two sides sits right after its neighbour.
  at.forEach((index, i) => {
    const guess = i ? at[i - 1] + 1 : 0;
    if (index < 0 && !at.includes(guess) && body[guess]?.text.length === paragraphs[i].text.length) at[i] = guess;
  });
  return at.map((index) => body[index] ?? null);
}

// ---------------------------------------------------------------- reading

function commentElements(comments: Document | undefined): Element[] {
  return Array.from(comments?.getElementsByTagNameNS(W, 'comment') ?? []);
}

function commentText(comment: Element): string {
  return Array.from(comment.getElementsByTagNameNS(W, 'p'), (p) => readParagraph(p).text.split(OBJECT).join(''))
    .join('\n')
    .trim();
}

const paraIdOf = (comment: Element) =>
  Array.from(comment.getElementsByTagNameNS(W, 'p')).at(-1)?.getAttributeNS(W14, 'paraId') ?? null;

function commentExOf(pkg: Package, comment: Element): Element | null {
  return pkg.exByPara.get(paraIdOf(comment) ?? '') ?? null;
}

/** Each comment's root: itself, or the comment it replies to. */
function rootsOf(pkg: Package): Map<string, string> {
  const elements = commentElements(pkg.comments?.doc);
  const idByPara = new Map(elements.map((c) => [paraIdOf(c), wAttr(c, 'id') ?? '']));
  const parent = new Map(
    elements.map((c) => {
      const parentPara = commentExOf(pkg, c)?.getAttributeNS(W15, 'paraIdParent');
      return [wAttr(c, 'id') ?? '', parentPara ? (idByPara.get(parentPara) ?? null) : null] as const;
    }),
  );
  const rootOf = (id: string, seen = new Set<string>()): string => {
    const up = parent.get(id);
    if (!up || seen.has(id)) return id;
    return rootOf(up, seen.add(id));
  };
  return new Map([...parent.keys()].map((id) => [id, rootOf(id)]));
}

export async function readReview(
  bytes: ArrayBuffer | Uint8Array,
  listed: readonly EditorParagraph[],
): Promise<DocxReview> {
  const pkg = await openPackage(bytes);
  const hasTrackedChanges = ['ins', 'del', 'moveFrom', 'moveTo'].some(
    (n) => pkg.document.getElementsByTagNameNS(W, n).length > 0,
  );
  const elements = commentElements(pkg.comments?.doc);
  if (!elements.length) return { threads: [], hasTrackedChanges };

  const paragraphs = readParagraphs(pkg.document);
  const paired = pairParagraphs(paragraphs, listed, pkg.documentPath);
  const roots = rootsOf(pkg);

  /** Where each comment sits: paragraph index and offset of its start and end. */
  const spots = new Map<string, { start?: [number, number]; end?: [number, number] }>();
  paragraphs.forEach((p, index) => {
    for (const m of p.markers) {
      const spot = spots.get(m.id) ?? {};
      if (m.kind === 'start') spot.start = [index, m.offset];
      else spot.end ??= [index, m.offset];
      spots.set(m.id, spot);
    }
  });

  const threads: (DocxThread & { order: number })[] = [];
  const replies = new Map<string, DocxComment[]>();
  const plain = (c: Element): DocxComment => ({
    id: wAttr(c, 'id') ?? '',
    author: wAttr(c, 'author') ?? '',
    date: wAttr(c, 'date'),
    text: commentText(c),
  });
  for (const c of elements) {
    const comment = plain(c);
    const root = roots.get(comment.id) ?? comment.id;
    if (!replies.has(root)) replies.set(root, []);
    if (root !== comment.id) {
      replies.get(root)!.push(comment);
      continue;
    }
    const { start, end } = spots.get(comment.id) ?? {};
    const ranges: TextRange[] = [];
    const quote: string[] = [];
    if (start && end) {
      for (let i = start[0]; i <= end[0]; i++) {
        const from = i === start[0] ? start[1] : 0;
        const to = i === end[0] ? end[1] : paragraphs[i].text.length;
        if (to <= from) continue;
        quote.push(paragraphs[i].text.slice(from, to));
        const shown = paired[i];
        if (!shown) continue;
        // Same length: the offsets agree. Otherwise mark the whole paragraph rather than a wrong word.
        const exact = shown.text.length === paragraphs[i].text.length;
        const range = exact ? { start: from, length: to - from } : { start: 0, length: shown.text.length };
        if (range.length) ranges.push({ blockId: shown.blockId, ...range });
      }
    }
    const at = start ?? end;
    threads.push({
      ...comment,
      resolved: ['1', 'true', 'on'].includes(commentExOf(pkg, c)?.getAttributeNS(W15, 'done') ?? ''),
      replies: replies.get(root)!,
      ranges,
      quote: quote.join(' ').split(OBJECT).join('').trim(),
      order: at ? at[0] * 1e6 + at[1] : Number.MAX_SAFE_INTEGER,
    });
  }
  return { threads: threads.sort((a, b) => a.order - b.order), hasTrackedChanges };
}

// ---------------------------------------------------------------- writing

/** Split a run before `node` (and inside it, at `offset`); returns the run that starts there. */
function splitRun(run: Element, node: Element, offset: number): Element {
  const right = run.cloneNode(false) as Element;
  const props = Array.from(run.children).find((c) => isW(c, 'rPr'));
  if (props) right.appendChild(props.cloneNode(true));
  let from: Element = node;
  if (offset > 0) {
    from = node.cloneNode(false) as Element;
    const text = node.textContent ?? '';
    node.textContent = text.slice(0, offset);
    from.textContent = text.slice(offset);
    for (const t of [node, from]) t.setAttributeNS(XML, 'xml:space', 'preserve');
    node.after(from);
  }
  let moving: Element | null = from;
  while (moving) {
    const following: Element | null = moving.nextElementSibling;
    right.appendChild(moving);
    moving = following;
  }
  run.after(right);
  return right;
}

/** Put `marker` into the paragraph at a text offset: before what starts there, or after what ends there. */
function placeAt(element: Element, offset: number, side: 'start' | 'end', marker: Element): void {
  const { atoms } = readParagraph(element);
  const atom =
    side === 'start'
      ? atoms.find((a) => offset < a.start + a.text.length)
      : atoms.find((a) => offset > a.start && offset <= a.start + a.text.length);
  if (!atom) {
    if (side === 'start' || !atoms.length) element.appendChild(marker);
    else atoms[0].first.before(marker);
    return;
  }
  const inside = offset - atom.start;
  if (side === 'start') {
    const leading = atoms.find((a) => a.first === atom.first) === atom;
    if (!atom.node || (inside <= 0 && leading)) atom.first.before(marker);
    else splitRun(atom.first, atom.node, Math.max(inside, 0)).before(marker);
    return;
  }
  const trailing = atoms.filter((a) => a.last === atom.last).at(-1) === atom;
  const atEnd = inside === atom.text.length;
  if (!atom.node || (atEnd && trailing)) atom.last.after(marker);
  else if (atEnd) splitRun(atom.first, atom.node.nextElementSibling ?? atom.node, 0).before(marker);
  else splitRun(atom.first, atom.node, inside).before(marker);
}

function rangeMarker(document: Document, name: 'commentRangeStart' | 'commentRangeEnd', id: string): Element {
  const marker = document.createElementNS(W, `w:${name}`);
  marker.setAttributeNS(W, 'w:id', id);
  return marker;
}

function referenceRun(document: Document, id: string): Element {
  const run = document.createElementNS(W, 'w:r');
  const reference = document.createElementNS(W, 'w:commentReference');
  reference.setAttributeNS(W, 'w:id', id);
  run.appendChild(reference);
  return run;
}

function newParaId(pkg: Package): string {
  const used = new Set<string>();
  for (const doc of [pkg.document, pkg.comments?.doc]) {
    for (const p of Array.from(doc?.getElementsByTagNameNS(W, 'p') ?? []))
      used.add(p.getAttributeNS(W14, 'paraId') ?? '');
  }
  for (;;) {
    // Word refuses ids of 0x80000000 and above.
    const id = (1 + Math.floor(Math.random() * 0x7ffffffe)).toString(16).toUpperCase().padStart(8, '0');
    if (!used.has(id)) return id;
  }
}

/** The comment's row in `commentsExtended.xml`, created when the file predates it. */
function ensureCommentEx(pkg: Package, comment: Element): Element {
  const existing = commentExOf(pkg, comment);
  if (existing) return existing;
  let paraId = paraIdOf(comment);
  if (!paraId) {
    paraId = newParaId(pkg);
    let last = Array.from(comment.getElementsByTagNameNS(W, 'p')).at(-1);
    if (!last) comment.appendChild((last = comment.ownerDocument.createElementNS(W, 'w:p')));
    last.setAttributeNS(W14, 'w14:paraId', paraId);
  }
  const { doc } = pkg.commentsEx!;
  const ex = doc.createElementNS(W15, 'w15:commentEx');
  ex.setAttributeNS(W15, 'w15:paraId', paraId);
  ex.setAttributeNS(W15, 'w15:done', '0');
  doc.documentElement.appendChild(ex);
  pkg.exByPara.set(paraId, ex);
  return ex;
}

function newComment(pkg: Package, text: string, author: string): { id: string; element: Element } {
  const { doc } = pkg.comments!;
  // Ids are shared with nothing but other comments, yet markers can outlive their comment.
  const ids = [
    ...commentElements(doc),
    ...['commentRangeStart', 'commentRangeEnd', 'commentReference'].flatMap((n) =>
      Array.from(pkg.document.getElementsByTagNameNS(W, n)),
    ),
  ].map((c) => Number(wAttr(c, 'id')) || 0);
  const id = String(Math.max(-1, ...ids) + 1);
  const element = doc.createElementNS(W, 'w:comment');
  element.setAttributeNS(W, 'w:id', id);
  element.setAttributeNS(W, 'w:author', author);
  element.setAttributeNS(W, 'w:date', new Date().toISOString().replace(/\.\d+Z$/, 'Z'));
  element.setAttributeNS(
    W,
    'w:initials',
    author
      .split(/\s+/)
      .map((w) => w[0] ?? '')
      .join('')
      .slice(0, 3)
      .toUpperCase(),
  );
  for (const line of text.split('\n')) {
    const p = doc.createElementNS(W, 'w:p');
    const r = doc.createElementNS(W, 'w:r');
    const t = doc.createElementNS(W, 'w:t');
    t.setAttributeNS(XML, 'xml:space', 'preserve');
    t.textContent = line;
    r.appendChild(t);
    p.appendChild(r);
    element.appendChild(p);
  }
  doc.documentElement.appendChild(element);
  ensureCommentEx(pkg, element);
  return { id, element };
}

function markersOf(document: Document, id: string) {
  const find = (name: string) =>
    Array.from(document.getElementsByTagNameNS(W, name)).filter((m) => wAttr(m, 'id') === id);
  return { starts: find('commentRangeStart'), ends: find('commentRangeEnd'), references: find('commentReference') };
}

function addThread(
  pkg: Package,
  action: Extract<CommentAction, { kind: 'add' }>,
  listed: readonly EditorParagraph[],
): void {
  const paragraphs = readParagraphs(pkg.document);
  const paired = pairParagraphs(paragraphs, listed, pkg.documentPath);
  const locate = (point: TextPoint, side: 'start' | 'end') => {
    const index = paired.findIndex((p) => p?.blockId === point.blockId);
    if (index < 0) throw new Error('A comment cannot be placed here');
    const paragraph = paragraphs[index];
    const exact = paired[index]!.text.length === paragraph.text.length;
    return {
      index,
      element: paragraph.element,
      offset: exact ? point.offset : side === 'start' ? 0 : paragraph.text.length,
    };
  };
  let [from, to] = [locate(action.from, 'start'), locate(action.to, 'end')];
  if (from.index > to.index || (from.index === to.index && from.offset > to.offset)) {
    [from, to] = [locate(action.to, 'start'), locate(action.from, 'end')];
  }
  const { id } = newComment(pkg, action.text, action.author);
  // The end first: placing it does not move the start's offset.
  const end = rangeMarker(pkg.document, 'commentRangeEnd', id);
  placeAt(to.element, to.offset, 'end', end);
  end.after(referenceRun(pkg.document, id));
  placeAt(from.element, from.offset, 'start', rangeMarker(pkg.document, 'commentRangeStart', id));
}

/** Apply one action to the file's bytes and return the new bytes. */
export async function applyCommentAction(
  bytes: ArrayBuffer | Uint8Array,
  action: CommentAction,
  listed: readonly EditorParagraph[],
): Promise<Uint8Array> {
  const pkg = await openPackage(bytes);
  const comments = (pkg.comments ??= await createPart(pkg, COMMENTS));
  const commentsEx = (pkg.commentsEx ??= await createPart(pkg, COMMENTS_EX));

  if (action.kind === 'add') addThread(pkg, action, listed);
  else {
    const elements = commentElements(comments.doc);
    const root = elements.find((c) => wAttr(c, 'id') === action.threadId);
    if (!root) throw new Error('This comment is no longer in the document');
    if (action.kind === 'resolve') {
      ensureCommentEx(pkg, root).setAttributeNS(W15, 'w15:done', action.resolved ? '1' : '0');
    } else if (action.kind === 'reply') {
      const parentEx = ensureCommentEx(pkg, root);
      const { id, element } = newComment(pkg, action.text, action.author);
      ensureCommentEx(pkg, element).setAttributeNS(
        W15,
        'w15:paraIdParent',
        parentEx.getAttributeNS(W15, 'paraId') ?? '',
      );
      // Word keeps a reply over the same text as the comment it answers.
      const { starts, ends, references } = markersOf(pkg.document, action.threadId);
      starts[0]?.after(rangeMarker(pkg.document, 'commentRangeStart', id));
      const anchor = references[0]?.parentElement ?? ends[0];
      if (anchor) {
        const reference = referenceRun(pkg.document, id);
        anchor.after(reference);
        if (starts[0]) reference.before(rangeMarker(pkg.document, 'commentRangeEnd', id));
      }
    } else {
      const roots = rootsOf(pkg);
      for (const comment of elements) {
        const id = wAttr(comment, 'id') ?? '';
        if (roots.get(id) !== action.threadId) continue;
        const { starts, ends, references } = markersOf(pkg.document, id);
        for (const marker of [...starts, ...ends]) marker.remove();
        for (const reference of references) {
          const run = reference.parentElement;
          reference.remove();
          if (run && Array.from(run.children).every((c) => isW(c, 'rPr'))) run.remove();
        }
        commentExOf(pkg, comment)?.remove();
        comment.remove();
      }
    }
  }

  writePart(pkg.zip, pkg.documentPath, pkg.document);
  writePart(pkg.zip, comments.path, comments.doc);
  writePart(pkg.zip, commentsEx.path, commentsEx.doc);
  return pkg.zip.generateAsync({ type: 'uint8array', compression: 'DEFLATE' });
}
