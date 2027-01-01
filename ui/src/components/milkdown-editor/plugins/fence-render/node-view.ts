/**
 * NodeView for `code_block`, hosting the Render | Code tab strip.
 *
 * The `contentDOM` (the `<code>` element ProseMirror writes source text into)
 * always exists and remains the authoritative fence body — the tabs only
 * toggle visibility. That makes the Code pane a normal editor surface with the
 * host's undo, autosave and Markdown serialization. Render-pane edits dispatch
 * through `commit` into that same content.
 *
 * A language with no registered renderer falls through to the schema's own
 * `toDOM`, so every other fence behaves exactly as it did before.
 */

import { closeHistory } from '@milkdown/prose/history';
import { DOMSerializer, type Node as PMNode } from '@milkdown/prose/model';
import type { Decoration, EditorView, NodeView, NodeViewConstructor, ViewMutationRecord } from '@milkdown/prose/view';
import { fenceModeFromDecorations, setFenceMode, type FenceMode } from './fence-mode';
import { NO_HOST_SERVICES, type FenceHostServices } from './host-services';
import { getFenceRenderer, type FenceChrome, type FenceRenderer, type FenceTheme } from './registry';
import { ArrowDown, ArrowUp, GripVertical, Pencil, Trash2 } from 'lucide-react';
import { t } from '@lingui/core/macro';
import { pinOnScreen } from './on-screen';
import { keepFocus, el, iconButton, iconMarkup } from './renderers/dom';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import '@src/components/tags/quick/quick-tag.css';

/** Debounce for re-rendering while the user types in the source pane. */
const RENDER_DEBOUNCE_MS = 150;

let blockIdCounter = 0;

function currentTheme(): FenceTheme {
  return document.documentElement.classList.contains('light') ? 'light' : 'dark';
}

type AttributeListener = () => void;

interface AttributeWatch {
  observer: MutationObserver;
  listeners: Set<AttributeListener>;
}

const attributeWatches = new WeakMap<Element, Map<string, AttributeWatch>>();

/**
 * Subscribe to changes of one attribute on one element, sharing a single
 * `MutationObserver` across all subscribers.
 *
 * Every fence watches the same two signals — the theme class on `<html>` and
 * `contenteditable` on the editor root — so a per-instance observer would mean
 * 2N observers on 2 nodes for a document with N renderable fences, all woken by
 * the same mutation. Returns an unsubscribe that disconnects the observer once
 * its last listener goes away.
 */
function watchAttribute(target: Element, attribute: string, listener: AttributeListener): () => void {
  let byAttribute = attributeWatches.get(target);
  if (!byAttribute) {
    byAttribute = new Map();
    attributeWatches.set(target, byAttribute);
  }

  let watch = byAttribute.get(attribute);
  if (!watch) {
    const listeners = new Set<AttributeListener>();
    const observer = new MutationObserver(() => {
      // Copy first: a listener may unsubscribe itself while we iterate.
      for (const fn of [...listeners]) fn();
    });
    observer.observe(target, { attributes: true, attributeFilter: [attribute] });
    watch = { observer, listeners };
    byAttribute.set(attribute, watch);
  }

  const entry = watch;
  entry.listeners.add(listener);
  return () => {
    entry.listeners.delete(listener);
    if (entry.listeners.size === 0) {
      entry.observer.disconnect();
      byAttribute.delete(attribute);
    }
  };
}

/** Reproduces what ProseMirror does when no NodeView claims the node. */
function defaultFenceView(node: PMNode): NodeView {
  const toDOM = node.type.spec.toDOM;
  if (!toDOM) return {} as NodeView;
  const { dom, contentDOM } = DOMSerializer.renderSpec(document, toDOM(node));
  return { dom: dom as HTMLElement, contentDOM: contentDOM ?? undefined };
}

const ICONS = {
  grip: iconMarkup(GripVertical),
  up: iconMarkup(ArrowUp),
  down: iconMarkup(ArrowDown),
  remove: iconMarkup(Trash2),
  edit: iconMarkup(Pencil),
};

const actionButton = (testId: string, label: string, markup: string, onClick: () => void) =>
  iconButton('fence-render-action', testId, label, markup, onClick);

/** The nearest ancestor that scrolls vertically, or the page's own scroller. */
function scrollParent(node: HTMLElement): Element | null {
  for (let at = node.parentElement; at; at = at.parentElement) {
    if (at.scrollHeight <= at.clientHeight) continue;
    const { overflowY } = getComputedStyle(at);
    if (overflowY === 'auto' || overflowY === 'scroll') return at;
  }
  return document.scrollingElement;
}

const EDGE = 64;

/** While dragging near the scroller's top or bottom edge, scroll toward it — faster the closer. dragover repeats while the pointer rests. */
function edgeScroll(scroller: Element | null, clientY: number): void {
  if (!scroller) return;
  const box = scroller === document.scrollingElement ? { top: 0, bottom: window.innerHeight } : scroller.getBoundingClientRect();
  const fromTop = clientY - box.top;
  const fromBottom = box.bottom - clientY;
  if (fromTop < EDGE) scroller.scrollBy(0, -Math.ceil((EDGE - fromTop) / 3));
  else if (fromBottom < EDGE) scroller.scrollBy(0, Math.ceil((EDGE - fromBottom) / 3));
}

/** The gap between top-level blocks nearest `clientY`: its document position and its height on screen. */
function dropGap(view: EditorView, clientY: number): { pos: number; y: number } {
  let pos = 0;
  let last = { pos: 0, y: view.dom.getBoundingClientRect().top };
  for (let i = 0; i < view.state.doc.childCount; i++) {
    const child = view.state.doc.child(i);
    const box = (view.nodeDOM(pos) as HTMLElement | null)?.getBoundingClientRect();
    if (box) {
      if (clientY < box.top + box.height / 2) return { pos, y: box.top };
      last = { pos: pos + child.nodeSize, y: box.bottom };
    }
    pos += child.nodeSize;
  }
  return last;
}

class FenceRenderNodeView implements NodeView {
  dom: HTMLElement;
  contentDOM: HTMLElement;

  private node: PMNode;
  private readonly view: EditorView;
  private readonly getPos: () => number | undefined;
  private readonly renderer: FenceRenderer;
  private readonly blockId: string;
  /** Read per render, not captured, so host state stays live. */
  private readonly getHost: () => FenceHostServices;

  private readonly tabs: HTMLElement;
  private readonly preview: HTMLElement;
  private readonly source: HTMLElement;
  private readonly feedback: HTMLElement;
  private readonly renderTab: HTMLButtonElement;
  private readonly codeTab: HTMLButtonElement;

  /** The renderer's extra tabs, rebuilt from its `chrome` after each good render. */
  private viewTabs: HTMLButtonElement[] = [];
  /** The block's tag, and its pencil while the document is edited. */
  private tagPart: HTMLElement | null = null;
  /** Move up / move down / delete, at the end of the row: a block is moved and deleted as one piece. */
  private readonly actions: HTMLElement;
  /** What the row was last drawn from, so an unchanged block does not rebuild it. */
  private chromeKey = '';

  private mode: FenceMode;
  /** The extra view on screen, or null for the main one. Only meaningful in `render` mode. */
  private activeView: string | null = null;
  /** The renderer's own state across renders (`FenceRenderContext.memory`). */
  private readonly memory = new Map<string, unknown>();
  /** What the card on screen redraws when the project's blocks change (`FenceRenderContext.onBlocksChange`). */
  private onBlocks: (() => void) | null = null;
  private unwatch: (() => void)[] = [];
  private renderTimer: ReturnType<typeof setTimeout> | null = null;
  /**
   * Everything the last committed render depended on, as one comparable value.
   * Source text, theme and editability always change together as far as this
   * view is concerned — a single signature keeps the guard, the success path
   * and `commit` from drifting out of sync with each other.
   */
  private renderedSignature: string | null = null;
  /**
   * Whether the most recent attempt threw. Needed because the signature records
   * the last *successful* render: editing a good block to a bad one and then
   * back lands on a signature that already matches, so without this flag the
   * guard would skip the re-render and strand the error chip on a block whose
   * source is valid again.
   */
  private lastRenderFailed = false;
  /** Guards against a slow async render landing after a newer one. */
  private renderToken = 0;

  constructor(
    node: PMNode,
    view: EditorView,
    getPos: () => number | undefined,
    decorations: readonly Decoration[],
    renderer: FenceRenderer,
    getHost: () => FenceHostServices,
  ) {
    this.node = node;
    this.view = view;
    this.getPos = getPos;
    this.renderer = renderer;
    this.getHost = getHost;
    this.blockId = `fence-render-${++blockIdCounter}`;
    this.mode = fenceModeFromDecorations(decorations);

    this.dom = document.createElement('div');
    this.dom.className = 'fence-render-block';
    this.dom.setAttribute('data-language', node.attrs.language as string);
    this.dom.setAttribute('data-testid', 'fence-render-block');

    // ── tab strip ──
    this.tabs = document.createElement('div');
    this.tabs.className = 'fence-render-tabs';
    this.tabs.setAttribute('role', 'tablist');
    this.tabs.setAttribute('contenteditable', 'false');

    this.renderTab = this.makeTab(renderer.tabLabel, 'render');
    this.codeTab = this.makeTab('Code', 'code');
    this.actions = document.createElement('span');
    this.actions.className = 'fence-render-actions';
    this.drawActions();
    this.tabs.append(this.renderTab, this.codeTab, this.actions);

    // ── panes ──
    this.preview = document.createElement('div');
    this.preview.className = 'fence-render-preview';
    this.preview.setAttribute('role', 'tabpanel');
    this.preview.setAttribute('contenteditable', 'false');
    // No click-to-edit handler here on purpose. The Code tab is the affordance
    // now, and swallowing preview clicks would make interactive renderers (the
    // inline-editable interface card) impossible. `stopEvent` keeps ProseMirror
    // out of whatever the renderer puts in this pane.

    this.source = document.createElement('pre');
    this.source.className = 'fence-render-source';
    this.contentDOM = document.createElement('code');
    this.source.appendChild(this.contentDOM);

    // Validation belongs to the fence, not either pane. In particular, putting
    // it inside preview makes malformed YAML invisible at the exact moment the
    // author is correcting it in Code.
    this.feedback = document.createElement('div');
    this.feedback.className = 'fence-render-feedback';
    this.feedback.setAttribute('contenteditable', 'false');
    this.feedback.setAttribute('aria-live', 'polite');
    this.feedback.hidden = true;

    this.dom.append(this.tabs, this.preview, this.source, this.feedback);

    // Both signals are re-checked by the render guard, so these listeners can
    // schedule unconditionally: a mutation that changes nothing costs one
    // early-returning timer.
    //
    // Switching an asset between view and editor mode flips `editable` without
    // touching the document, so no `update()` arrives. ProseMirror mirrors the
    // flag onto its own `contenteditable`, which gives us something to watch.
    this.unwatch = [
      watchAttribute(document.documentElement, 'class', () => this.scheduleRender()),
      watchAttribute(view.dom, 'contenteditable', () => this.scheduleRender()),
    ];

    this.applyMode();
    this.scheduleRender(0);
  }

  /** Everything a render depends on, flattened for a single equality check. */
  private signature(code: string): string {
    return `${currentTheme()}\u0000${String(this.view.editable)}\u0000${this.activeView ?? ''}\u0000${code}`;
  }

  /**
   * A tab of the row. `viewId` is an extra view of the renderer (`null` = its
   * main one); both are `render` mode, so only "Code" changes the block's mode.
   */
  private makeTab(label: string, mode: FenceMode, viewId: string | null = null): HTMLButtonElement {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'fence-render-tab';
    button.textContent = label;
    button.setAttribute('role', 'tab');
    button.setAttribute('data-mode', mode);
    button.setAttribute('data-testid', `fence-render-tab-${viewId ?? mode}`);
    button.addEventListener('mousedown', (event) => {
      event.preventDefault();
      const pos = this.getPos();
      if (pos == null) return;
      if (mode === 'render' && viewId !== this.activeView) {
        this.activeView = viewId;
        this.markTabs();
        this.scheduleRender(0);
        // Already on the render side: nothing to switch, and the caret stays where it is.
        if (this.mode === 'render') return;
      }
      setFenceMode(this.view, pos, mode);
    });
    return button;
  }

  /** Redraw the extra tabs and the tag chip when the block's chrome changed. */
  private syncChrome(chrome: FenceChrome): void {
    const { openTag, pickTag: pick } = this.getHost();
    const pickTag = this.view.editable && this.renderer.retag ? pick : undefined;
    const key = JSON.stringify([chrome, !!openTag, !!pickTag]);
    if (key === this.chromeKey) return;
    this.chromeKey = key;

    this.viewTabs.forEach((tab) => tab.remove());
    this.viewTabs = (chrome.views ?? []).map((view) => {
      const tab = this.makeTab(view.label, 'render', view.id);
      tab.setAttribute('data-view', view.id);
      if (view.count != null) {
        const count = document.createElement('span');
        count.className = 'fence-render-tab-count';
        if (view.tone) count.setAttribute('data-tone', view.tone);
        count.textContent = String(view.count);
        tab.appendChild(count);
      }
      this.codeTab.before(tab);
      return tab;
    });

    this.tagPart?.remove();
    this.tagPart = null;
    // What a link to a tag in this document lands on (`useLandAtTag`).
    delete this.dom.dataset.blockTag;
    if (chrome.tag) {
      const { tag } = chrome;
      this.dom.dataset.blockTag = tag;
      // The app's tag pill (`TagPill`), as elements: a NodeView has no React tree to mount it in.
      const pill = el('span', 'tag-pill');
      pill.dataset.size = 'lg';
      const icon = iconMarkup(iconForType('tag'), 15);
      const name = openTag
        ? iconButton('tag-pill-open', 'fence-render-tag', t`Open tag ${tag}`, icon, () => openTag(tag))
        : el('span', 'tag-pill-open');
      if (!openTag) {
        name.dataset.testid = 'fence-render-tag';
        name.innerHTML = icon;
      }
      name.title = tag;
      name.append(el('span', 'truncate', tag.split('.').at(-1)));
      pill.append(name);
      if (pickTag) {
        const pencil = iconButton('tag-pen', 'fence-render-retag', t`Change tag ${tag}`, ICONS.edit, () =>
          pickTag(pencil, tag, this.retag),
        );
        pencil.setAttribute('aria-haspopup', 'dialog');
        pill.classList.add('tag-room');
        pill.append(pencil);
      }
      const lead = el('span', 'fence-render-tag');
      lead.append(pill);
      this.tagPart = lead;
      // The tag names the block: it leads the row, like a title.
      this.tabs.prepend(lead);
    }
    this.markTabs();
  }

  /** Write the tag picked for the block. The card did not make this edit, so unlike its own it is drawn again. */
  private retag = (tag: string): void => {
    const next = this.renderer.retag?.(this.node.textContent, tag);
    if (next == null) return;
    this.write(next, false);
    // Now, not after the typing delay: until then the card holds the old source, and an edit on it would write the old tag back.
    this.scheduleRender(0);
  };

  /** The row's own buttons: move up, move down, delete — delete asks first, in place. */
  private drawActions(confirming = false): void {
    if (confirming) {
      const yes = actionButton('fence-render-delete-yes', t`Delete`, t`Delete`, () => this.removeBlock());
      yes.classList.add('fence-render-action-danger');
      const no = actionButton('fence-render-delete-no', t`Keep`, t`Keep`, () => this.drawActions());
      this.actions.replaceChildren(el('span', 'fence-render-confirm', t`Delete this block?`), yes, no);
      yes.focus();
      return;
    }
    // A handle, not a button: it is dragged, never pressed. The arrows are the keyboard way to move.
    const grip = el('span', 'fence-render-action fence-render-grip');
    grip.draggable = true;
    grip.dataset.testid = 'fence-render-drag';
    grip.title = t`Drag to move`;
    grip.innerHTML = ICONS.grip;
    grip.addEventListener('dragstart', (event) => this.startDrag(event));
    // `data-step` lets a move find the same arrow on the block's new view.
    const up = actionButton('fence-render-move-up', t`Move block up`, ICONS.up, () => this.moveBlock(-1));
    up.dataset.step = '-1';
    const down = actionButton('fence-render-move-down', t`Move block down`, ICONS.down, () => this.moveBlock(1));
    down.dataset.step = '1';
    this.actions.replaceChildren(
      grip,
      up,
      down,
      actionButton('fence-render-delete', t`Delete block`, ICONS.remove, () => this.drawActions(true)),
    );
  }

  /**
   * Drag the whole block between the document's top-level blocks. The drop is ours,
   * not ProseMirror's: the other blocks' chrome swallows drag events, and a drop by
   * coordinates could land inside a quote or a list. A line marks where it will go.
   */
  private startDrag(event: DragEvent): void {
    const at = this.placed();
    if (!at || !event.dataTransfer) return;
    event.dataTransfer.effectAllowed = 'move';
    event.dataTransfer.setData('text/plain', at.node.textContent);
    event.dataTransfer.setDragImage(this.dom, 16, 16);

    const editor = this.view.dom;
    const scroller = scrollParent(editor);
    const marker = el('div', 'fence-render-drop-marker');
    const box = editor.getBoundingClientRect(); // a drag moves up and down; the editor's sides stay put
    marker.style.left = `${box.left}px`;
    marker.style.width = `${box.width}px`;
    document.body.appendChild(marker);
    let target: number | null = null;

    const over = (e: DragEvent) => {
      e.preventDefault();
      e.stopPropagation();
      if (e.dataTransfer) e.dataTransfer.dropEffect = 'move';
      edgeScroll(scroller, e.clientY);
      const gap = dropGap(this.view, e.clientY);
      target = gap.pos;
      marker.style.top = `${gap.y - 1}px`;
    };
    const drop = (e: DragEvent) => {
      e.preventDefault();
      e.stopPropagation();
      if (target != null) this.moveTo(target);
      end();
    };
    const end = () => {
      marker.remove();
      editor.removeEventListener('dragover', over, true);
      editor.removeEventListener('drop', drop, true);
      window.removeEventListener('dragend', end, true);
    };
    editor.addEventListener('dragover', over, true);
    editor.addEventListener('drop', drop, true);
    window.addEventListener('dragend', end, true);
  }

  /** Move the block to `target`, a position between two top-level blocks. */
  /** Move the block to the gap at `target`; returns where it now starts, or null when it did not move. */
  private moveTo(target: number): number | null {
    const at = this.placed();
    if (!at) return null;
    const end = at.pos + at.node.nodeSize;
    if (target >= at.pos && target <= end) return null; // dropped onto itself
    const to = target > at.pos ? target - at.node.nodeSize : target;
    this.view.dispatch(this.view.state.tr.delete(at.pos, end).insert(to, at.node));
    return to;
  }

  /** This block's place in the document, while it is still this block. */
  private placed(): { pos: number; node: PMNode } | null {
    if (!this.view.editable) return null;
    const pos = this.getPos();
    if (pos == null) return null;
    const node = this.view.state.doc.nodeAt(pos);
    return node?.type === this.node.type ? { pos, node } : null;
  }

  /** Swap the block with its neighbour above (-1) or below (+1), whatever that neighbour is. */
  private moveBlock(step: -1 | 1): void {
    const at = this.placed();
    if (!at) return;
    const { state } = this.view;
    const $pos = state.doc.resolve(at.pos);
    const index = $pos.index();
    const parent = $pos.parent;
    if (index + step < 0 || index + step >= parent.childCount) return;
    const neighbour = parent.child(index + step);
    const gap = step < 0 ? at.pos - neighbour.nodeSize : at.pos + at.node.nodeSize + neighbour.nodeSize;
    const before = this.dom.querySelector(`[data-step="${step}"]`)?.getBoundingClientRect().top;
    const to = this.moveTo(gap);
    if (to == null) return;
    // The moved block is drawn anew: scroll so its arrow lands under the pointer again, so the next click moves it again.
    const arrow = (this.view.nodeDOM(to) as HTMLElement | null)?.querySelector<HTMLElement>(`[data-step="${step}"]`);
    if (!arrow || before == null) return;
    const scroller = scrollParent(this.view.dom);
    if (scroller) pinOnScreen(scroller, arrow, before, this.view.dom);
    arrow.focus({ preventScroll: true });
  }

  private removeBlock(): void {
    const at = this.placed();
    if (at) this.view.dispatch(this.view.state.tr.delete(at.pos, at.pos + at.node.nodeSize));
  }

  /** An edit the card made, and has already drawn. */
  private commit = (rawSource: string, from: string): boolean => {
    if (!this.view.editable) return false;
    if (from.replace(/\n+$/, '') !== this.node.textContent) {
      this.scheduleRender(0);
      return false;
    }
    this.write(rawSource, true);
    return true;
  };

  /**
   * Replace the fence's source text from inside the render pane.
   *
   * `drawn` marks the new text as already-rendered *before* dispatching: the resulting
   * `update()` then finds nothing to do and skips the re-render, so interactive
   * DOM (and the user's focus in it) survives the commit. Without that guard,
   * every keystroke in an inline field would tear down the field it was typed
   * into.
   */
  private write(rawSource: string, drawn: boolean): void {
    // Defence in depth: a renderer is expected to hide its controls when the
    // host is read-only, but the render pane is outside ProseMirror's own
    // editable check, so refuse the write here too.
    if (!this.view.editable) return;
    const pos = this.getPos();
    if (pos == null) return;

    // A fence body never carries a trailing newline — the markdown serializer
    // emits the one before the closing ```. Renderers that build source with a
    // real serializer (`yaml`'s `toString()` always terminates with \n) would
    // otherwise grow a blank line inside the block on every commit.
    const nextSource = rawSource.replace(/\n+$/, '');
    if (nextSource === this.node.textContent) return;

    const { state } = this.view;
    const node = state.doc.nodeAt(pos);
    if (!node || node.type !== this.node.type) return;

    if (drawn) {
      // Record the full signature, not just the source: a commit during the very
      // first render would otherwise leave the theme/editable halves unset, and
      // that mismatch alone would trigger a redundant re-render.
      this.renderedSignature = this.signature(nextSource);
      this.lastRenderFailed = false;
    }
    // Invalidate any render still in flight. A renderer may commit from inside
    // its own `render()` call; without this, that render would resume after the
    // await and overwrite `renderedCode` with the pre-commit text, defeating the
    // suppression and causing an immediate second render.
    this.renderToken++;

    const from = pos + 1;
    const to = pos + node.nodeSize - 1;
    const tr = nextSource
      ? state.tr.replaceWith(from, to, this.view.state.schema.text(nextSource))
      : state.tr.delete(from, to);
    // Each edit is its own undo step; two quick ones would otherwise be undone together.
    this.view.dispatch(closeHistory(tr));

    // The card redraws itself after its own edit, but the tab row is ours: an
    // edit may change a counter or take a view away (a deleted statement's issues).
    try {
      const chrome = this.renderer.chrome?.(nextSource);
      if (chrome) this.syncChrome(chrome);
    } catch {
      // not a valid block: the row stays as the last good render left it
    }
  }

  private applyMode(): void {
    const showCode = this.mode === 'code';
    this.dom.setAttribute('data-mode', this.mode);
    this.source.hidden = !showCode;
    this.preview.hidden = showCode;
    this.markTabs();
  }

  /**
   * Which tab is the selected one. Touches only the tab row, which is chrome:
   * unlike `applyMode` it is safe outside ProseMirror's own update, where a
   * change to the block's root would be read back as an edit to the document.
   */
  private markTabs(): void {
    const showCode = this.mode === 'code';
    this.renderTab.setAttribute('aria-selected', String(!showCode && this.activeView == null));
    this.viewTabs.forEach((tab) =>
      tab.setAttribute('aria-selected', String(!showCode && tab.getAttribute('data-view') === this.activeView)),
    );
    this.codeTab.setAttribute('aria-selected', String(showCode));
  }

  private scheduleRender(delay = RENDER_DEBOUNCE_MS): void {
    if (this.renderTimer) clearTimeout(this.renderTimer);
    this.renderTimer = setTimeout(() => {
      this.renderTimer = null;
      void this.render();
    }, delay);
  }

  private async render(): Promise<void> {
    const code = this.node.textContent;
    if (!this.lastRenderFailed && this.signature(code) === this.renderedSignature) return;

    // Only now that a render will happen: the row costs the renderer a parse.
    // A block that does not parse keeps the row its last good render drew.
    let chrome: FenceChrome | null = null;
    try {
      chrome = this.renderer.chrome?.(code) ?? {};
    } catch {
      chrome = null;
    }
    // A view that went away (its last issue was fixed) leaves the main one on screen.
    if (chrome && this.activeView && !chrome.views?.some((view) => view.id === this.activeView)) {
      this.activeView = null;
    }
    const signature = this.signature(code);

    const token = ++this.renderToken;
    const theme = currentTheme();
    const editable = this.view.editable;
    // Moving and deleting change the document: an editor's controls only.
    this.actions.hidden = !editable;
    const host = document.createElement('div');
    host.className = 'fence-render-output';
    host.dataset.layout = this.renderer.layout ?? 'centered';

    try {
      await this.renderer.render(code, host, {
        theme,
        blockId: this.blockId,
        editable,
        host: this.getHost(),
        commit: this.commit,
        focusDocument: () => this.view.focus(),
        memory: this.memory,
        onBlocksChange: (redraw) => {
          if (!this.onBlocks) this.unwatch.push(this.getHost().blocks?.watch(() => this.onBlocks?.()) ?? (() => {}));
          this.onBlocks = redraw;
        },
        view: this.activeView ?? undefined,
      });
      if (token !== this.renderToken) return; // superseded by a newer render
      keepFocus(this.preview, () => this.preview.replaceChildren(host));
      if (chrome) this.syncChrome(chrome);
      this.clearError();
      this.renderedSignature = signature;
      this.lastRenderFailed = false;
    } catch (error) {
      if (token !== this.renderToken) return;
      this.lastRenderFailed = true;
      // Keep the last good output visible and append a chip, so a half-typed
      // block degrades to "stale diagram + error" rather than going blank.
      this.showError(error);
    }
  }

  private clearError(): void {
    this.feedback.replaceChildren();
    this.feedback.hidden = true;
  }

  private showError(error: unknown): void {
    const chip = document.createElement('div');
    chip.className = 'fence-render-error';
    chip.setAttribute('data-testid', 'fence-render-error');
    chip.setAttribute('role', 'alert');
    chip.textContent = error instanceof Error ? error.message : String(error);
    this.feedback.replaceChildren(chip);
    this.feedback.hidden = false;
  }

  update(node: PMNode, decorations: readonly Decoration[]): boolean {
    if (node.type !== this.node.type) return false;
    // A changed info string means a different (or no) renderer — let
    // ProseMirror rebuild the view rather than trying to swap in place.
    if (node.attrs.language !== this.node.attrs.language) return false;

    const textChanged = node.textContent !== this.node.textContent;
    this.node = node;

    const nextMode = fenceModeFromDecorations(decorations);
    if (nextMode !== this.mode) {
      this.mode = nextMode;
      this.applyMode();
    }
    // The delay is for typing on the Code tab. A card on screen is drawn at once: until then it is outdated, and an edit on it is refused.
    if (textChanged) this.scheduleRender(this.mode === 'code' ? RENDER_DEBOUNCE_MS : 0);
    return true;
  }

  private isChrome(target: globalThis.Node): boolean {
    return (
      this.tabs.contains(target) ||
      this.preview.contains(target) ||
      this.feedback.contains(target)
    );
  }

  /** The tabs, preview and validation feedback are chrome, not editable content. */
  stopEvent(event: Event): boolean {
    const target = event.target as globalThis.Node | null;
    return target ? this.isChrome(target) : false;
  }

  /**
   * Renderer output (SVG, cards) must never be parsed back into the document.
   * `ViewMutationRecord` also covers selection changes, which we ignore in the
   * chrome for the same reason. So are attributes of the block's own element: its
   * tag and the light on it are ours, and reading them back would redraw the block.
   */
  ignoreMutation(mutation: ViewMutationRecord): boolean {
    return this.isChrome(mutation.target) || (mutation.type === 'attributes' && mutation.target === this.dom);
  }

  destroy(): void {
    for (const off of this.unwatch) off();
    this.unwatch = [];
    if (this.renderTimer) clearTimeout(this.renderTimer);
    this.renderToken++;
  }
}

/**
 * Build the `code_block` NodeView constructor.
 *
 * Takes a *getter* for host services rather than the services themselves: the
 * plugin is created once at editor construction, but navigation and the active
 * project change under it.
 */
export function createFenceNodeViewConstructor(
  getHost: () => FenceHostServices = () => NO_HOST_SERVICES,
): NodeViewConstructor {
  return (node, view, getPos, decorations) => {
    const renderer = getFenceRenderer(node.attrs.language as string);
    if (!renderer) return defaultFenceView(node);
    return new FenceRenderNodeView(node, view, getPos, decorations, renderer, getHost);
  };
}

/** Default-wired constructor, for tests and for hosts with nothing to lend. */
export const fenceNodeViewConstructor: NodeViewConstructor = createFenceNodeViewConstructor();
