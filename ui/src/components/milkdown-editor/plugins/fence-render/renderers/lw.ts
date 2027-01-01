import { t } from '@lingui/core/macro';
/**
 * The lw (langware) blocks of a statement doc render as cards (`docs/lw.md`).
 *
 * - `statements`: one numbered row per statement — its sentence, and whether
 *   it was stated or proven. What violates the statements today is the block's
 *   Issues tab, the files they are about its References tab, and what must be
 *   built its Requirements tab; each exists only when the block has any, and
 *   carries a counter. A statement's exceptions open under it (`lw-exceptions.ts`).
 * - `test_debug` (what tagit writes in a rules doc): the tag, when the rules
 *   were proven, what they depend on and the tests they are bound to, then the
 *   rules as statements.
 *
 * A statements block's tag is drawn by the host, as a chip at
 * the end of the tab row (`chrome`), so the card has no header line.
 *
 * In an editable host a statement's sentence is click-to-edit: the typed text,
 * which may run over several lines, goes into the block's YAML as it is
 * (`lw-edit.ts`), and statements can be added and deleted there. A sentence cannot break a
 * tag or a dependency, so it needs no check against the rest of the project.
 * What a block depends on is picked from the project's blocks, those that use it left out.
 * Everything else — issues, files — is written by
 * `flow tag put` (the `langit` and `tagit` skills), which does that check, or
 * by hand on the Code tab.
 *
 * Everything a statements card shows is in the block, except what uses it and which of its
 * links lead nowhere: those the host knows (`BlockLinks`). A
 * `test_debug` card also asks the tag index where its bound tests are now.
 */

import { TriangleAlert, Trash2, Waypoints, X } from 'lucide-react';

import { linkKind, tagBeside, usersOf } from '@src/components/tags/block-index';
import type { BlockLinks } from '../host-services';
import { registerFenceRenderer, type FenceChrome, type FenceRenderContext, type FenceRenderer } from '../registry';
import { ensureBreadcrumbContext, peekBreadcrumbContext } from './breadcrumb-context';
import { formatSiteLabel } from './breadcrumb-schema';
import { applyCardEdit } from './card-edit';
import { ADD_ICON, addButton, editable, el, iconButton, iconMarkup, keepAs, keepFocus, ownDirection } from './dom';
import { drawInline } from './inline-markdown';
import { applyLwEdit, type LwEdit } from './lw-edit';
import { addExceptions, followEdit, syncPanels, type Panel } from './lw-exceptions';
import {
  LW_BASES,
  parseLwBlock,
  type LwBasis,
  type LwBlock,
  type LwBlockKind,
  type LwFileRef,
  type LwSite,
  type LwStatement,
  splitAbout,
} from './lw-schema';
import { basisWords } from '@src/components/ui/basis-badge';
import { MODE_ICONS } from '@src/components/view-mode/mode-vocabulary';
import { chipRow, fileNameChip, siteChip } from './site-chip';
import { resolveRelPath } from './source-location';

const DELETE_ICON = iconMarkup(Trash2);
const LINKS_ICON = iconMarkup(Waypoints, 14);
const UNLINK_ICON = iconMarkup(X, 11);
const GONE_ICON = iconMarkup(TriangleAlert, 11);
const CHAT_ICON = iconMarkup(MODE_ICONS.vibe);

function section(label: string, body: HTMLElement): HTMLElement {
  const wrap = el('div', 'lw-card-section');
  wrap.appendChild(el('div', 'lw-card-label', label));
  wrap.appendChild(body);
  return wrap;
}

/** A tag as a chip: a button that opens something, or only a label. */
function tagChip(name: string, testId: string, open?: (chip: HTMLElement) => void): HTMLElement {
  const chip = el(open ? 'button' : 'span', 'lw-card-tag-chip', name);
  chip.setAttribute('data-testid', testId);
  if (open) {
    chip.setAttribute('type', 'button');
    chip.addEventListener('click', () => open(chip));
  }
  return chip;
}

function dependsOn(label: string, tags: string[], ctx: FenceRenderContext): HTMLElement {
  const { openTag } = ctx.host;
  const row = el('div', 'lw-card-chips');
  row.append(...tags.map((name) => tagChip(name, 'lw-depends-on', openTag && (() => openTag(name)))));
  return section(label, row);
}

/** One end of a link of the block `self`. `repair` is what a click does when no block has the tag. */
function linkChip(
  tag: string,
  self: string,
  testId: string,
  { host }: FenceRenderContext,
  repair?: (chip: HTMLElement) => void,
): HTMLElement {
  const kind = linkKind(host.blocks?.index(), tag);
  const missing = kind === 'missing';
  const name = tagBeside(tag, self);
  const open = { block: () => host.blocks?.open(tag), elsewhere: () => host.openTag?.(tag), missing: repair }[kind];
  const chip = keepAs(tagChip(missing ? t`${name} · not found` : name, testId, open), `${testId}-${tag}`);
  chip.title = missing ? t`No statement has the tag ${tag}` : tag;
  if (missing) {
    chip.dataset.missing = 'true';
    chip.insertAdjacentHTML('afterbegin', GONE_ICON);
  }
  return chip;
}

/** What the block depends on and what uses it, side by side. Nothing to show in a document that is only read: `null`. */
function linksRow(block: LwBlock, links: BlockLinks, ctx: FenceRenderContext, edit: (change: LwEdit) => void): HTMLElement | null {
  const users = usersOf(links.index(), block.tag);
  if (!ctx.editable && !block.dependsOn.length && !users.length) return null;
  const row = el('div', 'lw-card-section lw-links');
  row.setAttribute('data-testid', 'lw-links');
  const part = (label: string, chips: HTMLElement[]) => {
    const list = el('div', 'lw-card-chips');
    list.append(...chips);
    row.appendChild(section(label, list));
  };
  const pick = (anchor: HTMLElement, was: string | null) =>
    links.pick(anchor, block.tag, block.dependsOn, (now) => edit({ kind: 'link', was, now }));

  const deps = block.dependsOn.map((tag) => {
    const chip = linkChip(tag, block.tag, 'lw-depends-on', ctx, ctx.editable ? (at) => pick(at, tag) : undefined);
    if (!ctx.editable) return chip;
    const wrap = el('span', 'lw-link');
    const offId = `lw-link-off-${tag}`;
    const off = iconButton('lw-link-off', offId, t`Take off ${tag}`, UNLINK_ICON, () => edit({ kind: 'link', was: tag, now: null }));
    wrap.append(chip, keepAs(off, offId));
    return wrap;
  });
  if (ctx.editable) {
    const add = keepAs(
      iconButton('fence-render-action', 'lw-link-add', t`Add a dependency`, ADD_ICON, () => pick(add, null)),
      'lw-link-add',
    );
    add.setAttribute('aria-haspopup', 'dialog');
    deps.push(add);
  }
  if (deps.length) part(t`Depends on`, deps);
  if (users.length) {
    part(
      t`Used by`,
      users.map((tag) => linkChip(tag, block.tag, 'lw-used-by', ctx)),
    );
  }
  const open = iconButton('fence-render-action lw-links-open', 'lw-links-open', t`Open in Statements`, LINKS_ICON, () =>
    links.open(block.tag),
  );
  row.appendChild(keepAs(open, 'lw-links-open'));
  return row;
}

function fileChip(file: LwFileRef, root: string | null, ctx: FenceRenderContext): HTMLElement {
  return siteChip('lw-file', formatSiteLabel(file), resolveRelPath(file.relPath, root, file.line), ctx);
}

function fileChips(statement: LwStatement, root: string | null, ctx: FenceRenderContext): HTMLElement {
  const chips = el('div', 'lw-card-chips');
  statement.about.forEach((file) => chips.appendChild(fileChip(file, root, ctx)));
  return chips;
}

function showBasis(select: HTMLSelectElement, basis: LwBasis): void {
  select.value = basis;
  select.dataset.basis = basis;
}

/** A statement's basis. With `pick` (an editable card) the badge is a dropdown that changes it. */
function basisBadge(statement: LwStatement, pick?: (basis: LwBasis) => void): HTMLElement | null {
  if (!statement.basis) return null;
  const words = basisWords();
  if (pick) {
    const select = el('select', 'basis-badge');
    select.setAttribute('data-testid', 'lw-basis');
    select.setAttribute('aria-label', t`Change state`);
    select.title = t`Change state`;
    LW_BASES.forEach((basis) => select.appendChild(new Option(words[basis], basis)));
    showBasis(select, statement.basis);
    select.addEventListener('change', () => pick(select.value as LwBasis));
    return select;
  }
  const badge = el('span', 'basis-badge', words[statement.basis]);
  badge.dataset.basis = statement.basis;
  return badge;
}

/** "pass", or how many issues. */
function verdictBadge(count: number): HTMLElement {
  const badge = el('span', 'lw-card-badge', count === 0 ? t`pass` : count === 1 ? t`1 issue` : t`${count} issues`);
  badge.setAttribute('data-testid', 'lw-verdict');
  badge.setAttribute('data-verdict', count === 0 ? 'pass' : 'issues');
  return badge;
}

/** A file location written inside a sentence: `flow_sdk/utils/machine_id.py:29`. At least one folder, so a bare `a.b` is not one. */
const LOCATION = /(?:[\w.@-]+\/)+[\w@-]+\.\w+(?::\d+)?/g;

/**
 * An issue's sentence with each file location in it drawn as a chip: the file's
 * name (and line), the whole path on hover, a click previews the file there.
 */
function issueText(issue: string, root: string | null, ctx: FenceRenderContext): HTMLElement {
  const text = el('span', 'lw-card-issue-text');
  let at = 0;
  for (const found of issue.matchAll(LOCATION)) {
    text.append(issue.slice(at, found.index), fileNameChip('lw-location', found[0], root, ctx));
    at = found.index + found[0].length;
  }
  text.append(issue.slice(at));
  return text;
}

/** One issue. `locations` (the Issues tab) draws the files it names as chips. */
function issueLine(issue: string, labelled: boolean, locations?: { root: string | null; ctx: FenceRenderContext }): HTMLElement {
  const line = el('div', 'lw-card-issue');
  line.setAttribute('data-testid', 'lw-issue');
  if (labelled) line.appendChild(el('span', 'lw-card-issue-label', t`issue`));
  line.appendChild(locations ? issueText(issue, locations.root, locations.ctx) : el('span', 'lw-card-issue-text', issue));
  return line;
}

/**
 * One row of a card: a sentence, its badges, and whatever is listed under it.
 * `number` is the statement's place in its block (a statement has no id): the
 * same number names it on the Statements, Issues and References tabs.
 */
function row(
  testId: string,
  text: HTMLElement,
  badges: (HTMLElement | null)[],
  body: HTMLElement[] = [],
  number?: number,
): HTMLElement {
  const node = el('div', 'lw-card-row');
  node.setAttribute('data-testid', testId);
  const head = el('div', 'lw-card-row-head');
  if (number != null) {
    const chip = el('span', 'lw-card-number', String(number));
    chip.setAttribute('data-testid', 'lw-number');
    head.appendChild(chip);
  }
  head.appendChild(text);
  const shown = badges.filter((badge): badge is HTMLElement => badge != null);
  if (shown.length) {
    const wrap = el('span', 'lw-card-badges');
    shown.forEach((badge) => wrap.appendChild(badge));
    head.appendChild(wrap);
  }
  node.appendChild(head);
  body.forEach((child) => node.appendChild(child));
  return node;
}

function rowsSection(label: string, rows: HTMLElement[]): HTMLElement {
  const list = el('div', 'lw-card-rows');
  rows.forEach((node) => list.appendChild(node));
  return section(label, list);
}

/** The extra views of a statements block: what is violated, and the files it is about. */
const VIEW = { issues: 'issues', references: 'references', requirements: 'requirements' } as const;

/** The statements of a block with their numbers, so a filtered list keeps them. */
const numbered = (block: LwBlock) => block.statements.map((statement, index) => ({ statement, number: index + 1 }));

/** What the chat is asked to do with the issues of the block `tag`. */
const analyzePrompt = (tag: string) =>
  `Check the latest status of the issues in the statements block \`${tag}\`.
Read the code each issue is about, as it is today: an issue that is fixed is removed, one that changed is corrected, one that still holds stays as it is.
If any changed, update the block with \`flow tag put\` (the langit skill has the format). Change only its \`issues\`: everything else in the block stays exactly as it is.
Then say in short what changed, or that nothing did.`;

/** Has the chat check the block's issues against today's code. */
function analyzeButton(tag: string, { host }: FenceRenderContext): HTMLElement {
  const label = t`Check these issues against today's code and update them`;
  const button = iconButton('fence-render-action lw-card-analyze', 'lw-analyze', label, CHAT_ICON, () => {
    button.disabled = true;
    void host.askChat?.(analyzePrompt(tag)).finally(() => (button.disabled = false));
  });
  button.append(t`Analyze`);
  return button;
}

/** The Issues view: each violated statement, with its issues under it. */
function issuesView(block: LwBlock, root: string | null, ctx: FenceRenderContext): HTMLElement {
  const rows = numbered(block)
    .filter(({ statement }) => statement.issues.length)
    .map(({ statement, number }) =>
      row(
        'lw-issues-of',
        drawInline(el('span', 'lw-card-text lw-card-text-strong'), statement.text),
        [verdictBadge(statement.issues.length)],
        statement.issues.map((issue) => issueLine(issue, false, { root, ctx })),
        number,
      ),
    );
  const view = rowsSection(t`Issues`, rows);
  if (ctx.host.askChat) view.firstElementChild!.append(analyzeButton(block.tag, ctx));
  return view;
}

/** The References view: each statement that names files, with a chip per file. */
function referencesView(block: LwBlock, root: string | null, ctx: FenceRenderContext): HTMLElement {
  const rows = numbered(block)
    .filter(({ statement }) => statement.about.length)
    .map(({ statement, number }) =>
      row(
        'lw-references-of',
        drawInline(el('span', 'lw-card-text lw-card-text-strong'), statement.text),
        [],
        [fileChips(statement, root, ctx)],
        number,
      ),
    );
  return rowsSection(t`References`, rows);
}

/** The Requirements view: what must be built to make the block's statements true. */
function requirementsView(block: LwBlock): HTMLElement {
  return rowsSection(
    t`Requirements`,
    block.requirements.map((text) => row('lw-requirement', el('span', 'lw-card-text', text), [])),
  );
}

/**
 * A statement is reordered by dragging its number onto another row: the number is the handle, so the
 * sentence stays a text field (a draggable row would take the text selection away).
 */
function dragByNumber(node: HTMLElement, index: number, edit: (change: LwEdit) => void): void {
  const handle = node.querySelector<HTMLElement>('[data-testid="lw-number"]');
  if (!handle) return;
  handle.draggable = true;
  handle.classList.add('lw-card-drag');
  handle.title = t`Drag to reorder`;
  node.dataset.statement = String(index);
  handle.addEventListener('dragstart', (event) => {
    event.dataTransfer?.setData('application/x-lw-statement', String(index));
    if (event.dataTransfer) event.dataTransfer.effectAllowed = 'move';
    node.classList.add('lw-card-dragging');
  });
  handle.addEventListener('dragend', () => node.classList.remove('lw-card-dragging'));
  node.addEventListener('dragover', (event) => {
    if (!event.dataTransfer?.types.includes('application/x-lw-statement')) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = 'move';
    node.classList.add('lw-card-drop');
  });
  node.addEventListener('dragleave', () => node.classList.remove('lw-card-drop'));
  node.addEventListener('drop', (event) => {
    const from = Number(event.dataTransfer?.getData('application/x-lw-statement'));
    node.classList.remove('lw-card-drop');
    if (Number.isNaN(from)) return;
    event.preventDefault();
    edit({ kind: 'move', from, to: index });
  });
}

/** The line above a statement, or after the last one, shown on hover: a click adds one there. */
function insertLine(index: number, edit: (change: LwEdit) => void): HTMLElement {
  return iconButton('lw-card-insert', `lw-statement-insert-${index}`, t`Add statement here`, ADD_ICON, () =>
    edit({ kind: 'add', text: t`New statement`, at: index }),
  );
}

/**
 * The Statements view: each sentence and its basis. In an editable host a
 * sentence is click-to-edit, its basis is picked on its badge, each statement can be deleted (while more than one
 * is left) or dragged to a new place, and one is added on any line of the list or from the row at the end.
 */
function statementsView(block: LwBlock, root: string | null, ctx: FenceRenderContext, panels: Panel[], edit: (change: LwEdit) => void): HTMLElement {
  const deletable = ctx.editable && block.statements.length > 1;
  const withExceptions = ctx.editable || hasExceptions(block);
  const rows = block.statements.map((statement, index) => {
    const node = row(
      'lw-statement',
      ownDirection(
        keepAs(
          editable(
            'lw-card-text',
            statement.text,
            `lw-statement-text-${index}`,
            ctx.editable,
            (text) => edit({ kind: 'text', statement: index, text }),
            { multiline: true, draw: drawInline },
          ),
          sentenceKey(statement.text),
        ),
      ),
      [basisBadge(statement, ctx.editable ? (basis) => edit({ kind: 'basis', statement: index, basis }) : undefined)],
      [],
      index + 1,
    );
    if (withExceptions) addExceptions(node, statement, index, { ctx, root, panels, editable: ctx.editable, edit });
    if (ctx.editable) node.appendChild(insertLine(index, edit));
    if (deletable) {
      dragByNumber(node, index, edit);
      const remove = el('button', 'lw-card-delete');
      remove.type = 'button';
      remove.setAttribute('data-testid', `lw-statement-delete-${index}`);
      remove.setAttribute('aria-label', t`Delete statement ${index + 1}`);
      remove.title = t`Delete this statement`;
      remove.innerHTML = DELETE_ICON;
      remove.addEventListener('click', () => edit({ kind: 'delete', statement: index }));
      node.firstElementChild!.appendChild(remove);
    }
    return node;
  });
  if (ctx.editable) {
    const end = el('div', 'lw-card-row');
    end.append(
      insertLine(rows.length, edit),
      addButton('lw-statement-add', t`Add statement`, () => edit({ kind: 'add', text: t`New statement` })),
    );
    rows.push(end);
  }
  return rowsSection(t`Statements`, rows);
}

const hasExceptions = (block: LwBlock) => block.statements.some((statement) => statement.exceptions.length > 0);

/** Which statements have their exceptions open, and what is half-typed there: kept for as long as the block is on screen. */
function openPanels(ctx: FenceRenderContext): Panel[] {
  const kept = ctx.memory?.get('exceptions') as Panel[] | undefined;
  if (kept) return kept;
  const panels: Panel[] = [];
  ctx.memory?.set('exceptions', panels);
  return panels;
}

/** The rules of a `test_debug` card: each sentence with pass or its issues, and its files, in one list. */
function rulesSection(block: LwBlock, root: string | null, ctx: FenceRenderContext, panels: Panel[]): HTMLElement {
  const withExceptions = hasExceptions(block);
  const rows = block.statements.map((statement, index) => {
    const node = row(
      'lw-statement',
      drawInline(el('span', 'lw-card-text'), statement.text),
      [basisBadge(statement), verdictBadge(statement.issues.length)],
      [
        ...statement.issues.map((issue) => issueLine(issue, true)),
        ...(statement.about.length ? [fileChips(statement, root, ctx)] : []),
      ],
    );
    // The rules are written by `tagit`: their exceptions are read here, not changed.
    if (withExceptions) addExceptions(node, statement, index, { ctx, root, panels, editable: false, edit: () => {} });
    return node;
  });
  return rowsSection(t`Statements`, rows);
}

/** Draw the links of a card, in place of the ones it has: the statements under them are left as they are. */
function drawLinks(card: HTMLElement, block: LwBlock, ctx: FenceRenderContext, edit: (change: LwEdit) => void): void {
  const links = ctx.host.blocks;
  if (!links) return;
  const index = links.index();
  const key = JSON.stringify([block.dependsOn.map((tag) => [tag, linkKind(index, tag)]), usersOf(index, block.tag)]);
  if (card.dataset.links === key) return; // the list may be open at one of its buttons
  card.dataset.links = key;
  keepFocus(card, () => {
    card.querySelector('.lw-links')?.remove();
    const row = linksRow(block, links, ctx, edit);
    if (row) card.prepend(row);
  });
}

function buildCard(
  block: LwBlock,
  ctx: FenceRenderContext,
  panels: Panel[],
  edit: (change: LwEdit) => void,
): HTMLElement {
  const root = ctx.host.documentProjectRoot();
  const card = el('div', 'lw-card');
  card.setAttribute('data-testid', `lw-${block.kind}-card`);

  if (ctx.view === VIEW.issues) card.appendChild(issuesView(block, root, ctx));
  else if (ctx.view === VIEW.references) card.appendChild(referencesView(block, root, ctx));
  else if (ctx.view === VIEW.requirements) card.appendChild(requirementsView(block));
  else {
    if (!ctx.host.blocks && block.dependsOn.length) card.appendChild(dependsOn(t`Depends on`, block.dependsOn, ctx));
    card.appendChild(statementsView(block, root, ctx, panels, edit));
    drawLinks(card, block, ctx, edit);
  }
  return card;
}

function buildTestDebug(block: LwBlock, sites: LwSite[], root: string | null, ctx: FenceRenderContext, panels: Panel[]): HTMLElement {
  const wrap = el('div', 'test-debug');
  wrap.setAttribute('data-testid', 'lw-test_debug-card');

  const card = el('div', 'breadcrumb-card');
  const header = el('div', 'breadcrumb-card-header');
  const tag = el('span', 'breadcrumb-card-tag', block.tag);
  tag.setAttribute('data-testid', 'lw-tag');
  header.appendChild(tag);
  if (block.proven) {
    const proven = el('span', 'breadcrumb-card-provenance', t`proven ${block.proven}`);
    proven.setAttribute('data-testid', 'lw-proven');
    header.appendChild(proven);
  }
  card.appendChild(header);
  if (block.dependsOn.length) card.appendChild(dependsOn(t`Depends on`, block.dependsOn, ctx));
  if (sites.length) {
    const rows = el('div', 'breadcrumb-card-sites');
    sites.forEach((site, index) =>
      rows.appendChild(
        chipRow(`lw-site-${index}`, formatSiteLabel(site), resolveRelPath(site.relPath, root, site.line), site.note, ctx),
      ),
    );
    card.appendChild(rows);
  }
  wrap.appendChild(card);

  const rules = el('div', 'lw-card');
  rules.appendChild(rulesSection(block, root, ctx, panels));
  wrap.appendChild(rules);
  return wrap;
}

/**
 * The bound tests move as code is edited, so the rows the tag index knows win
 * over the ones written in the block, as on the `breadcrumb` card.
 *
 * @internal exported for tests, which need the card without a NodeView.
 */
export function renderTestDebugCard(code: string, host: HTMLElement, ctx: FenceRenderContext): void {
  const block = parseLwBlock('test_debug', code);
  const root = ctx.host.documentProjectRoot();
  const panels = openPanels(ctx);
  const paint = () => {
    syncPanels(panels, block);
    const live = root ? peekBreadcrumbContext(block.tag, root)?.sites : undefined;
    host.replaceChildren(buildTestDebug(block, live?.length ? live : block.sites, root, ctx, panels));
  };
  if (root) {
    ensureBreadcrumbContext(block.tag, root, () => {
      if (host.isConnected) paint();
    });
  }
  paint();
}

/**
 * The block for `source`. The tab row (`lwChrome`) and the card are drawn from
 * the same text one after the other, so the last parse is kept and reused.
 */
let lastParse: { kind: LwBlockKind; source: string; block: LwBlock } | null = null;

function parse(kind: LwBlockKind, source: string): LwBlock {
  if (lastParse?.kind !== kind || lastParse.source !== source) lastParse = { kind, source, block: parseLwBlock(kind, source) };
  return lastParse.block;
}

/** `source` after `change`, or `source` itself when the result would not be a block: an edit never breaks one. */
function edited(kind: LwBlockKind, source: string, change: LwEdit): string {
  try {
    const next = applyLwEdit(source, change);
    parse(kind, next);
    return next;
  } catch {
    return source;
  }
}

/** A statement has no id: its sentence is what a redraw finds it by. */
const sentenceKey = (text: string) => `sentence:${text}`;

/**
 * Draw the card for `source`, and redraw it against the new source after an
 * edit of its own: the host skips the re-render its own commit would trigger
 * (so the field keeps focus), and the next edit must start from current text.
 *
 * Throws on a block that does not match its schema; the NodeView turns that
 * into an inline chip and keeps whatever was rendered last.
 */
function draw(kind: LwBlockKind, source: string, host: HTMLElement, ctx: FenceRenderContext, panels: Panel[]): void {
  const block = parse(kind, source);
  syncPanels(panels, block);
  const relink = () => {
    const card = host.querySelector<HTMLElement>('.lw-card');
    if (card && !ctx.view) drawLinks(card, block, ctx, edit);
  };
  const edit = (change: LwEdit) => {
    const next = edited(kind, source, change);
    if (next === source) return;
    if (!ctx.commit(next, source)) {
      draw(kind, source, host, ctx, panels);
      return;
    }
    followEdit(panels, change, block);
    if (change.kind === 'text') {
      // The card already shows it. Drawing it anew would take away the button whose press ended the typing, and lose the click.
      const statement = block.statements[change.statement];
      const { text, basis } = parse(kind, next).statements[change.statement];
      Object.assign(statement, { text, basis });
      source = next;
      const field = host.querySelector<HTMLElement>(`[data-testid="lw-statement-text-${change.statement}"]`);
      if (field) drawInline(keepAs(field, sentenceKey(text)), text);
      const badge = field?.closest('.lw-card-row')?.querySelector<HTMLSelectElement>('[data-testid="lw-basis"]');
      if (badge && basis) showBasis(badge, basis);
      return;
    }
    if (change.kind === 'link') {
      block.dependsOn = parse(kind, next).dependsOn;
      source = next;
      relink();
      // On the new one, its way out in view; or, with it gone, in the document, so undo reaches the edit.
      if (change.now == null) ctx.focusDocument?.();
      else host.querySelector<HTMLElement>(`[data-keep="lw-depends-on-${change.now}"]`)?.focus();
      return;
    }
    draw(kind, next, host, ctx, panels);
    // The delete button is gone with its row: hand focus to the document, so undo reaches the edit.
    if (change.kind === 'delete' || change.kind === 'exception-delete') ctx.focusDocument?.();
    if (change.kind === 'exception') host.querySelector<HTMLElement>(`[data-testid="lw-exceptions-${change.statement}"]`)?.focus();
    // The badge was redrawn: keep the keyboard on it.
    if (change.kind === 'basis') {
      host.querySelectorAll('[data-testid="lw-statement"]')[change.statement]?.querySelector('select')?.focus();
    }
    if (change.kind === 'add') {
      // The new statement is there to be typed over: put the caret in it, all of it selected.
      const fields = host.querySelectorAll<HTMLElement>('[data-testid^="lw-statement-text-"]');
      const field = fields[change.at ?? fields.length - 1];
      field?.focus();
      if (field) field.ownerDocument.getSelection()?.selectAllChildren(field);
    }
  };
  host.replaceChildren(buildCard(block, ctx, panels, edit));
  ctx.onBlocksChange?.(relink);
}

/** @internal exported for tests, which need the card without a NodeView. */
export function renderLwCard(kind: LwBlockKind, code: string, host: HTMLElement, ctx: FenceRenderContext): void {
  draw(kind, code, host, ctx, openPanels(ctx));
}

/**
 * The block's tab row: its tag, an Issues tab when something is violated, a
 * References tab when a statement names a file and a Requirements tab when
 * the block has requirements — each with its count.
 *
 * @internal exported for tests.
 */
export function lwChrome(kind: LwBlockKind, code: string): FenceChrome {
  const block = parse(kind, code);
  const issues = block.statements.reduce((n, statement) => n + statement.issues.length, 0);
  const files = block.statements.reduce((n, statement) => n + statement.about.length, 0);
  const views = [];
  if (issues) views.push({ id: VIEW.issues, label: t`Issues`, count: issues, tone: 'warn' as const });
  if (files) views.push({ id: VIEW.references, label: t`References`, count: files });
  if (block.requirements.length) {
    views.push({ id: VIEW.requirements, label: t`Requirements`, count: block.requirements.length });
  }
  return { tag: block.tag, views };
}

/** One renderer per block kind: its fence language, its tab label, how it draws. */
const RENDERERS: FenceRenderer[] = [
  {
    language: 'statements',
    tabLabel: 'Statements',
    layout: 'block',
    render: (code, host, ctx) => renderLwCard('statements', code, host, ctx),
    chrome: (code) => lwChrome('statements', code),
    retag: (code, tag) => applyCardEdit(code, 'tag', tag),
  },
  { language: 'test_debug', tabLabel: 'Test debug', layout: 'block', render: renderTestDebugCard },
];

RENDERERS.forEach(registerFenceRenderer);
