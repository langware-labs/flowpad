import { Trans, useLingui } from '@lingui/react/macro';
import {
  Editor,
  rootCtx,
  defaultValueCtx,
  editorViewCtx,
  serializerCtx,
  editorViewOptionsCtx,
  parserCtx,
  remarkStringifyOptionsCtx,
} from '@milkdown/core';
import { Milkdown, MilkdownProvider, useEditor, useInstance } from '@milkdown/react';
import {
  commonmark,
  toggleStrongCommand,
  toggleEmphasisCommand,
  toggleInlineCodeCommand,
  wrapInHeadingCommand,
  turnIntoTextCommand,
  wrapInBulletListCommand,
  wrapInOrderedListCommand,
  createCodeBlockCommand,
  linkSchema,
} from '@milkdown/preset-commonmark';
import { gfm, insertTableCommand } from '@milkdown/preset-gfm';
import { tableBlock } from '@milkdown/components/table-block';
import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ComponentProps, type ReactNode } from 'react';
import { createPortal, flushSync } from 'react-dom';
import { MarkdownFindBar, isFindShortcut } from './MarkdownFindBar';
import { listener, listenerCtx } from '@milkdown/plugin-listener';
import { prism, prismConfig } from '@milkdown/plugin-prism';
import { emoji } from '@milkdown/plugin-emoji';
import { history } from '@milkdown/plugin-history';
import { trailing } from '@milkdown/plugin-trailing';
import { $prose, callCommand } from '@milkdown/utils';
import type { MilkdownPlugin } from '@milkdown/ctx';
import type { Ctx } from '@milkdown/ctx';
import type { EditorState } from '@milkdown/prose/state';
import { Selection, TextSelection } from '@milkdown/prose/state';
import type { MarkType, Node as PMNode, ResolvedPos } from '@milkdown/prose/model';
import type { EditorView } from '@milkdown/prose/view';
import { dataContext, VFSPath, type TypeId } from '@sdk';
import { LOCAL_COMPUTE_NODE } from '@src/navigation/asset-doc-types';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { openFilePreview } from '@src/components/file-preview/file-preview';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import {
  Bold,
  Italic,
  Code,
  Heading1,
  Heading2,
  Heading3,
  List,
  ListOrdered,
  SquareCode,
  Pilcrow,
  ExternalLink,
  Link as LinkIcon,
  Check,
  X,
  Pencil,
  Unlink,
  ChevronsRight,
  ChevronsLeft,
  Languages,
  AlignLeft,
  AlignCenter,
  AlignRight,
  AlignJustify,
  Table as TableIcon,
  WandSparkles,
} from 'lucide-react';

import './milkdown.css';
import './plugins/fence-render/fence-render.css';
import { configureRefractor } from './plugins/prism-languages';
import { fenceRenderPlugins, fenceHostServicesCtx, type BlockLinks, type FenceHostServices } from './plugins/fence-render';
import { changeMarksKey, changeMarksPlugin, type ChangeMark } from './plugins/change-marks';
import { BlockSelector } from '@src/components/tags/BlockSelector';
import { QuickTagAt, type TypedTag } from '@src/components/tags/quick/QuickTag';
import type { BlockIndex } from '@src/components/tags/block-index';
import { useBlocks } from '@src/components/tags/use-blocks';
import { docScroller, onNextAction } from './plugins/fence-render/on-screen';
import { useLandAtTag } from './use-land-at-tag';
import { docTagsKey, docTagsPlugin, type DocTags } from './plugins/doc-tags';
import {
  canAddTag,
  createTagMentionsPlugin,
  openTagMenu,
  tagMentionsKey,
  type TagMentions,
  type TagPlace,
} from './plugins/tag-mentions';
import { TagMentionMenu } from './TagMentionMenu';
import {
  commentSlot,
  commentWidgetsKey,
  commentWidgetsPlugin,
  type CommentAnchorMark,
} from './plugins/comment-widgets';
// Concrete fence renderers self-register on import. Listed here, at the
// composition point, rather than inside the plugin — the same direction
// `AssetsPage` imports its column modules, and it keeps `fence-render/` free of
// any dependency on the renderers built on top of it.
import './plugins/fence-render/renderers/mermaid';
import { toDisplay, toSource } from './source-text';
import { sourceBullet, tightLists } from './plugins/list-spread';
import './plugins/fence-render/renderers/interface';
import './plugins/fence-render/renderers/breadcrumb';
import './plugins/fence-render/renderers/lw';
import './plugins/fence-render/renderers/card';
import {
  bidiPlugins,
  setDirCommand,
  unsetDirCommand,
  setAlignCommand,
  unsetAlignCommand,
  type BidiDir,
  type BidiAlign,
} from './plugins/bidi';

/**
 * Returns the 1-indexed start line of each top-level CommonMark block in the body.
 *
 * Used to map ProseMirror's top-level child index ↔ body line number for the
 * caret-line tracking feature. Recognizes paragraphs, headings, lists, fenced
 * code blocks (treated as one block; internal blank lines don't split). Top-level
 * HTML comment blocks are an edge case where this can drift from the rendered
 * doc's child count — accepted approximation for v1.
 */
function getBlockStartLines(body: string): number[] {
  const lines = body.split('\n');
  const starts: number[] = [];
  let inFence = false;
  let inBlock = false;
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    const isFenceMarker = /^\s*(```|~~~)/.test(line);
    if (inFence) {
      if (isFenceMarker) inFence = false;
      continue;
    }
    if (isFenceMarker) {
      starts.push(i + 1);
      inFence = true;
      inBlock = true;
      continue;
    }
    if (!line.trim()) {
      inBlock = false;
      continue;
    }
    if (!inBlock) {
      starts.push(i + 1);
      inBlock = true;
    }
  }
  return starts;
}

/**
 * A project's absolute root directory on disk.
 *
 * `fs_storage_mount_path` is the field that actually holds it — it is what
 * `Project.getProjectByPath` longest-prefix-matches against. `cwd` is a
 * secondary. Deliberately NO `name` fallback: a project's name is not a path,
 * and falling back to it silently produced a *relative* root that resolved
 * source pointers to unopenable paths.
 */
function projectRootOf(
  project: { fs_storage_mount_path?: string | null; cwd?: string | null } | null | undefined,
): string | null {
  const root = project?.fs_storage_mount_path || project?.cwd || '';
  return root.startsWith('/') ? root : null;
}

/** Top-level child index of the caret in the doc, or null if not resolvable. */
function caretBlockIndex(view: EditorView): number | null {
  const sel = view.state.selection;
  if (!sel) return null;
  const $from = sel.$from;
  if ($from.depth === 0) return null;
  return $from.index(0);
}

/** Keyboard gestures that can mutate a ProseMirror document without `beforeinput`. */
function isEditingKey(event: KeyboardEvent): boolean {
  if (event.key.length === 1 && !event.ctrlKey && !event.metaKey) return true;
  if (['Backspace', 'Delete', 'Enter', 'Tab'].includes(event.key)) return true;
  if (!event.ctrlKey && !event.metaKey) return false;
  return ['b', 'i', 'v', 'x', 'y', 'z'].includes(event.key.toLowerCase());
}

/**
 * Modes the Milkdown WYSIWYG renderer understands.
 * Raw-markdown ('markdown') is rendered by a separate Monaco pane in wrappers,
 * never by this component.
 */
export type MilkdownEditorMode = 'view' | 'review' | 'editor';

/** A "change this" request on a selection: what was selected and what to do with it. */
export interface RequestedChange {
  quote: string;
  from: number;
  to: number;
  instruction: string;
}

export interface RequestChangeOpts {
  /** "Change now": queue it and run the queue at once. */
  runNow?: boolean;
}

/** Comments drawn in the doc: where each one sits, and its card. */
export interface CommentLayer {
  marks: readonly CommentAnchorMark[];
  renderCard: (id: string) => ReactNode;
}

interface MilkdownEditorProps {
  content: string;
  onChange?: (content: string) => void;
  /** Fires for trusted editor input or an explicit editing command, never content sync. */
  onUserEdit?: () => void;
  /** Defaults to 'editor'. 'view' and 'review' disable editing and hide the toolbar. */
  editorMode?: MilkdownEditorMode;
  plugins?: MilkdownPlugin[];
  onLinkClick?: (href: string) => void;
  /**
   * Shows the "Change this…" wand on the selection toolbar. The editor asks for
   * the instruction itself and hands back the selected text, its range and the
   * instruction — the host queues it (it is never applied here).
   */
  onRequestChange?: (change: RequestedChange, opts?: RequestChangeOpts) => void;
  /** Queued change requests to mark on the text (highlight + numbered pin). */
  changeMarks?: readonly ChangeMark[];
  /** The doc's comment threads, each drawn as a card after the passage it quotes. */
  commentLayer?: CommentLayer;
  /** The document's own project, which need not be the open one: its tags are that project's, and its blocks link there. */
  projectId?: string | null;
  /** The file header's `tag` and `depends_on`, drawn as chips under the title. */
  docTags?: DocTags;
  /** A block's tag was changed on its chip: the host keeps the file header's `tags` in step. Absent: a tag is only a label. */
  onBlockTagChange?: (from: string, to: string) => void;
  /** Saves what is not saved yet: a tag is about to be renamed in every file, this one too. */
  onBeforeTagRename?: () => Promise<unknown>;
  /** Sends a block's prompt to the chat beside the document (`FenceHostServices.askChat`). */
  onAskChat?: FenceHostServices['askChat'];
  /**
   * Optional outer ref that mirrors the internal editor instance. Lets host
   * components (e.g. the wiki toolbar) issue ProseMirror transactions like
   * `editorRef.current?.action((ctx) => ...)`.
   */
  editorRef?: React.MutableRefObject<Editor | null>;
  /**
   * Slot rendered at the right end of the static toolbar bar. Used by the
   * MarkdownEditor to inject wiki actions ("Add entity link") next to the
   * built-in Bold/Italic/Heading buttons. Inherits the toolbar's edit-mode
   * gating — hidden in view/review modes.
   */
  toolbarRight?: React.ReactNode;
  /**
   * Optional host for the edit toolbar. `undefined` keeps the toolbar above the
   * document; an element portals it into that host; `null` opts into external
   * placement while the host ref is mounting (so no extra toolbar flashes).
   */
  toolbarPortalTarget?: HTMLElement | null;
  /**
   * Fires when the caret moves to a different top-level block. The `bodyLine`
   * is 1-indexed against the `content` prop (body markdown). Approximate when
   * the caret lands inside a multi-line block (returns the block's start line).
   */
  onCursorLineChange?: (bodyLine: number) => void;
  /**
   * 1-indexed body line to restore the caret to on mount. Captured at first
   * render — later prop changes do not move the caret.
   */
  initialLine?: number | null;
  /**
   * Names the document so its scroll offset survives the editor unmounting (a
   * tab switch). Omit to start at the top on every mount.
   */
  scrollKey?: string;
  /** Open at the first block tagged so, or under it, instead of the remembered offset. `onLanded`: the link is used. */
  landAtTag?: string;
  onLanded?: () => void;
  /**
   * Document-wide base direction sourced from the file's `direction` frontmatter
   * key (`ltr` | `rtl`). When set, applied as `dir=...` on the editor wrapper —
   * blockquote bars, list bullets, indent, and table cell alignment flip to the
   * correct side via CSS logical properties. Omit (or pass `undefined`) for the
   * default LTR behavior with no `dir` attribute emitted.
   */
  direction?: 'ltr' | 'rtl';
}

// ── Link popup (hover + toolbar) ──────────────────────────────────────────────

type LinkPopupState =
  | { mode: 'view'; rect: DOMRect; href: string; anchor: HTMLElement }
  | { mode: 'edit'; rect: DOMRect; href: string; range: { from: number; to: number } }
  | { mode: 'new'; rect: DOMRect; href: string; range: { from: number; to: number } };

function LinkPopup({
  state,
  onOpen,
  onEdit,
  onApply,
  onRemove,
  onClose,
  onMouseEnter,
  onMouseLeave,
}: {
  state: LinkPopupState;
  onOpen: (href: string) => void;
  onEdit: () => void;
  onApply: (href: string) => void;
  onRemove: () => void;
  onClose: () => void;
  onMouseEnter?: () => void;
  onMouseLeave?: () => void;
}) {
  const { t } = useLingui();
  const { rect, mode, href } = state;
  const [value, setValue] = useState(href);
  useEffect(() => {
    setValue(href);
  }, [href, mode]);

  const showAbove = rect.top > 56;
  const left = Math.min(Math.max(8, rect.left), window.innerWidth - 320);
  const isInput = mode === 'edit' || mode === 'new';

  return (
    <div
      style={{
        position: 'fixed',
        top: showAbove ? rect.top - 4 : rect.bottom + 4,
        left,
        transform: showAbove ? 'translateY(-100%)' : 'none',
        zIndex: 9999,
      }}
      onMouseEnter={onMouseEnter}
      onMouseLeave={onMouseLeave}
      className="flex items-center gap-1.5 rounded-md border bg-popover px-2 py-1 shadow-md"
      data-testid="milkdown-link-popup"
      data-mode={mode}
    >
      {isInput ? (
        <>
          <input
            autoFocus
            value={value}
            onChange={(e) => setValue(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault();
                onApply(value.trim());
              } else if (e.key === 'Escape') {
                e.preventDefault();
                onClose();
              }
            }}
            placeholder="https://..."
            className="h-6 w-[240px] rounded border bg-transparent px-1.5 text-xs outline-none focus:border-primary"
            data-testid="milkdown-link-input"
          />
          <button
            type="button"
            onMouseDown={(e) => {
              e.preventDefault();
              onApply(value.trim());
            }}
            title={t`Apply`}
            className="flex items-center rounded px-1 py-0.5 text-xs hover:bg-muted"
            data-testid="milkdown-link-apply"
          >
            <Check className="h-3 w-3" />
          </button>
          <button
            type="button"
            onMouseDown={(e) => {
              e.preventDefault();
              onClose();
            }}
            title={t`Cancel`}
            className="flex items-center rounded px-1 py-0.5 text-xs hover:bg-muted"
          >
            <X className="h-3 w-3" />
          </button>
        </>
      ) : (
        <>
          <span className="max-w-[180px] truncate text-xs text-muted-foreground">{href}</span>
          <div className="h-3.5 w-px bg-border" />
          <button
            type="button"
            onMouseDown={(e) => {
              e.preventDefault();
              e.stopPropagation();
              onOpen(href);
            }}
            className="flex items-center gap-1 whitespace-nowrap rounded px-1.5 py-0.5 text-xs font-medium hover:bg-muted"
            title={t`Open link`}
          >
            <ExternalLink className="h-3 w-3" />
            <Trans>Open</Trans>
          </button>
          <button
            type="button"
            onMouseDown={(e) => {
              e.preventDefault();
              e.stopPropagation();
              onEdit();
            }}
            className="flex items-center rounded px-1 py-0.5 text-xs hover:bg-muted"
            title={t`Edit link`}
            data-testid="milkdown-link-edit"
          >
            <Pencil className="h-3 w-3" />
          </button>
          <button
            type="button"
            onMouseDown={(e) => {
              e.preventDefault();
              e.stopPropagation();
              onRemove();
            }}
            className="flex items-center rounded px-1 py-0.5 text-xs hover:bg-muted"
            title={t`Remove link`}
            data-testid="milkdown-link-remove"
          >
            <Unlink className="h-3 w-3" />
          </button>
        </>
      )}
    </div>
  );
}

// Find the contiguous link-mark run containing `pos`. Returns ProseMirror range + href, or null.
function findLinkRangeAtPos(
  state: EditorState,
  linkType: MarkType,
  pos: number,
): { from: number; to: number; href: string } | null {
  const $pos = state.doc.resolve(pos);
  const parent = $pos.parent;
  if (!parent.isTextblock) return null;
  const parentStart = $pos.start();
  const parentOffset = $pos.parentOffset;

  const markAt = (offset: number): string | null => {
    if (offset < 0 || offset >= parent.content.size) return null;
    const after = parent.childAfter(offset);
    if (!after.node) return null;
    const mark = after.node.marks.find((m) => m.type === linkType);
    return mark ? (mark.attrs.href as string) : null;
  };

  let href = markAt(parentOffset);
  if (!href && parentOffset > 0) href = markAt(parentOffset - 1);
  if (!href) return null;

  let acc = parentStart;
  let from = -1;
  let to = -1;
  for (let i = 0; i < parent.childCount; i++) {
    const child = parent.child(i);
    const childStart = acc;
    const childEnd = acc + child.nodeSize;
    const m = child.marks.find((mm) => mm.type === linkType);
    const sameRun = m && m.attrs.href === href;
    if (sameRun) {
      if (from === -1) from = childStart;
      to = childEnd;
    } else if (from !== -1 && pos >= from && pos <= to) {
      return { from, to, href };
    } else {
      from = -1;
      to = -1;
    }
    acc = childEnd;
  }
  if (from !== -1 && pos >= from && pos <= to) return { from, to, href };
  return null;
}

// Find the ProseMirror position of an anchor DOM element (the first text descendant).
function posForAnchor(view: EditorView, anchor: HTMLElement): number | null {
  const walker = document.createTreeWalker(anchor, NodeFilter.SHOW_TEXT);
  const first = walker.nextNode();
  if (!first) return null;
  try {
    return view.posAtDOM(first, 0);
  } catch {
    return null;
  }
}

// ── Toolbar active state ──────────────────────────────────────────────────────

/**
 * `null` ≡ attr is unset on every paragraph/heading in the selection (the
 * default — no DOM `dir` attribute emitted). `'mixed'` ≡ the selection
 * crosses paragraphs with different values. Otherwise the shared value
 * across the selection.
 */
type BidiActiveDir = 'ltr' | 'rtl' | 'auto' | null | 'mixed';
type BidiActiveAlign = 'start' | 'end' | 'center' | 'justify' | null | 'mixed';

interface ActiveState {
  bold: boolean;
  italic: boolean;
  inlineCode: boolean;
  headingLevel: number; // 0 = not a heading
  bulletList: boolean;
  orderedList: boolean;
  codeBlock: boolean;
  table: boolean; // selection is inside a table (cursor in a cell or a cell selection)
  link: boolean; // cursor is inside or selection contains a link
  canAddLink: boolean; // selection is non-empty, not already a link, not in code block
  canAddTag: boolean; // in one paragraph, not in code nor in a link
  bidiDir: BidiActiveDir;
  bidiAlign: BidiActiveAlign;
}

const EMPTY_ACTIVE: ActiveState = {
  bold: false,
  italic: false,
  inlineCode: false,
  headingLevel: 0,
  bulletList: false,
  orderedList: false,
  codeBlock: false,
  table: false,
  link: false,
  canAddLink: false,
  canAddTag: true, // the caret starts at the top
  bidiDir: null,
  bidiAlign: null,
};

function getActiveState(state: EditorState): ActiveState {
  const { selection, schema } = state;
  const $from = selection?.$from;
  if (!$from) return EMPTY_ACTIVE;

  const { from, to, empty } = selection;
  const markActive = (markName: string): boolean => {
    const markType = schema.marks[markName];
    if (!markType) return false;
    if (empty) return !!(state.storedMarks || $from.marks()).find((m) => m.type === markType);
    return state.doc.rangeHasMark(from, to, markType);
  };

  const bold = markActive('strong');
  const italic = markActive('em');
  const inlineCode = markActive('code');
  const link = markActive('link');

  const parent = $from.parent;
  const headingLevel = parent.type.name === 'heading' ? (parent.attrs.level as number) : 0;
  const codeBlock = parent.type.name === 'code_block' || parent.type.name === 'fence';

  let bulletList = false;
  let orderedList = false;
  let table = false;
  for (let depth = $from.depth; depth > 0; depth--) {
    const node = $from.node(depth);
    if (node.type.name === 'table') table = true;
    if (node.type.name === 'bullet_list') bulletList = true;
    if (node.type.name === 'ordered_list') orderedList = true;
  }

  const canAddLink = !empty && !link && !codeBlock;

  // Compute the selection's effective bidi direction and alignment. Only
  // paragraph and heading are bidi-bearing in phases 4–5. A selection
  // crossing nodes with different values surfaces as 'mixed' — the toolbar
  // shows no button as pressed but the first click resolves the whole
  // selection.
  let bidiDir: BidiActiveDir | undefined;
  let bidiAlign: BidiActiveAlign | undefined;
  state.doc.nodesBetween(from, to, (node) => {
    if (!node.isTextblock) return;
    if (node.type.name !== 'paragraph' && node.type.name !== 'heading') return;
    const nodeDir = (node.attrs.dir ?? null) as BidiActiveDir;
    const nodeAlign = (node.attrs.align ?? null) as BidiActiveAlign;
    if (bidiDir === undefined) bidiDir = nodeDir;
    else if (bidiDir !== nodeDir) bidiDir = 'mixed';
    if (bidiAlign === undefined) bidiAlign = nodeAlign;
    else if (bidiAlign !== nodeAlign) bidiAlign = 'mixed';
  });
  // Empty selection that didn't hit any block above (defensive — shouldn't
  // happen given $from.parent, but nodesBetween treats from===to as empty).
  if (bidiDir === undefined || bidiAlign === undefined) {
    const p = $from.parent;
    const inBidiBlock = p.type.name === 'paragraph' || p.type.name === 'heading';
    if (bidiDir === undefined) {
      bidiDir = inBidiBlock ? ((p.attrs.dir ?? null) as BidiActiveDir) : null;
    }
    if (bidiAlign === undefined) {
      bidiAlign = inBidiBlock ? ((p.attrs.align ?? null) as BidiActiveAlign) : null;
    }
  }

  return {
    bold,
    italic,
    inlineCode,
    headingLevel,
    bulletList,
    orderedList,
    codeBlock,
    table,
    link,
    canAddLink,
    canAddTag: canAddTag(state),
    bidiDir,
    bidiAlign,
  };
}

/**
 * The table-block component hides the row/column handle as soon as the pointer comes within
 * 8px of a cell edge (it shows its "+" add-line handle there instead). The row handle sits just
 * left of the table and the column handle just above it, so reaching either crosses that strip
 * and the handle vanishes under the pointer. Along the table's outer left and top edges, keep the
 * component from seeing the move: the handle that is showing stays put until it is reached.
 */
const TABLE_EDGE_PX = 8; // the table-block component's own edge threshold

function keepTableHandlesReachable(e: PointerEvent) {
  // The table the pointer is over: the block also holds a hidden drag-preview copy.
  const table = (e.target as Element).closest('.milkdown-table-block table');
  if (!table) return;
  const rect = table.getBoundingClientRect();
  if (e.clientX < rect.left + TABLE_EDGE_PX || e.clientY < rect.top + TABLE_EDGE_PX) e.stopPropagation();
}

// ── Toolbar ───────────────────────────────────────────────────────────────────

interface FormatButtonProps {
  title: string;
  icon: React.ReactNode;
  active?: boolean;
  disabled?: boolean;
  testId?: string;
  onMouseDown: (e: React.MouseEvent) => void;
}

/** Shared icon button for both static toolbar and selection popup. */
export function FormatButton({ title, icon, active, disabled, testId, onMouseDown }: FormatButtonProps) {
  return (
    <button
      title={title}
      disabled={disabled}
      onMouseDown={onMouseDown}
      data-testid={testId}
      className={`flex h-7 w-7 items-center justify-center rounded hover:bg-muted hover:text-foreground disabled:cursor-not-allowed disabled:opacity-40 disabled:hover:bg-transparent disabled:hover:text-muted-foreground ${
        active ? 'bg-muted text-foreground' : 'text-muted-foreground'
      }`}
    >
      {icon}
    </button>
  );
}

/**
 * Bold + Italic + Inline code + Link + Tag cluster — reused by both the static
 * toolbar (along with headings/lists/code-block) and the SelectionToolbar
 * popup (which contains only this cluster).
 */
function TextFormatButtons({
  activeState,
  onRequestLink,
  onEditIntent,
}: {
  activeState: ActiveState;
  onRequestLink: () => void;
  onEditIntent: () => void;
}) {
  const { t } = useLingui();
  const [loading, get] = useInstance();
  const act = useCallback(
    (fn: (ctx: Ctx) => void) => {
      if (loading) return;
      onEditIntent();
      get().action(fn);
    },
    [loading, get, onEditIntent],
  );
  const { bold, italic, inlineCode, link, canAddLink, canAddTag } = activeState;
  const linkEnabled = link || canAddLink;
  const TagIcon = iconForType('tag');

  return (
    <>
      <FormatButton
        title={t`Bold`}
        icon={<Bold className="h-3.5 w-3.5" />}
        active={bold}
        onMouseDown={(e) => {
          e.preventDefault();
          act(callCommand(toggleStrongCommand.key));
        }}
      />
      <FormatButton
        title={t`Italic`}
        icon={<Italic className="h-3.5 w-3.5" />}
        active={italic}
        onMouseDown={(e) => {
          e.preventDefault();
          act(callCommand(toggleEmphasisCommand.key));
        }}
      />
      <FormatButton
        title={t`Inline code`}
        icon={<Code className="h-3.5 w-3.5" />}
        active={inlineCode}
        onMouseDown={(e) => {
          e.preventDefault();
          act(callCommand(toggleInlineCodeCommand.key));
        }}
      />
      <FormatButton
        title={link ? t`Edit link` : canAddLink ? t`Add link` : t`Select text to add a link`}
        icon={<LinkIcon className="h-3.5 w-3.5" />}
        active={link}
        disabled={!linkEnabled}
        testId="milkdown-toolbar-link"
        onMouseDown={(e) => {
          e.preventDefault();
          if (linkEnabled) onRequestLink();
        }}
      />
      {dataContext.caps.localFiles && (
        <FormatButton
          title={canAddTag ? t`Add tag` : t`A tag cannot be in code, in a link or across paragraphs`}
          icon={<TagIcon className="h-3.5 w-3.5" />}
          disabled={!canAddTag}
          testId="milkdown-toolbar-tag"
          onMouseDown={(e) => {
            e.preventDefault();
            if (!loading) get().action((ctx) => openTagMenu(ctx.get(editorViewCtx)));
          }}
        />
      )}
    </>
  );
}

function MilkdownToolbar({
  activeState,
  onRequestLink,
  onEditIntent,
  rightSlot,
  embedded = false,
}: {
  activeState: ActiveState;
  onRequestLink: () => void;
  onEditIntent: () => void;
  rightSlot?: React.ReactNode;
  embedded?: boolean;
}) {
  const { t } = useLingui();
  const [loading, get] = useInstance();

  const act = useCallback(
    (fn: (ctx: Ctx) => void) => {
      if (loading) return;
      onEditIntent();
      get().action(fn);
    },
    [loading, get, onEditIntent],
  );

  const headingBtn = (title: string, icon: React.ReactNode, fn: (ctx: Ctx) => void, active = false) => (
    <FormatButton
      title={title}
      icon={icon}
      active={active}
      onMouseDown={(e) => {
        e.preventDefault();
        act(fn);
      }}
    />
  );

  const { headingLevel, bulletList, orderedList, codeBlock, table, bidiDir, bidiAlign } = activeState;

  // Direction / alignment button click handlers: clicking the active button
  // clears the attr (back to default null); clicking an inactive button or
  // while 'mixed' sets that value across the whole selection.
  const onDirClick = (target: BidiDir) => {
    if (bidiDir === target) act(callCommand(unsetDirCommand.key));
    else act(callCommand(setDirCommand.key, target));
  };
  const onAlignClick = (target: BidiAlign) => {
    if (bidiAlign === target) act(callCommand(unsetAlignCommand.key));
    else act(callCommand(setAlignCommand.key, target));
  };
  // Direction / alignment controls are nonsensical inside code blocks
  // (always LTR, no line-level alignment) — disable both groups there.
  const dirDisabled = codeBlock;
  const alignDisabled = codeBlock;

  return (
    <div
      className={`flex flex-shrink-0 items-center gap-0.5 ${
        embedded ? 'rounded-md border bg-muted/20 px-1 py-0.5' : 'border-b bg-muted/20 px-2 py-1'
      }`}
      data-testid="milkdown-toolbar"
      data-embedded={embedded ? 'true' : 'false'}
    >
      <TextFormatButtons activeState={activeState} onRequestLink={onRequestLink} onEditIntent={onEditIntent} />
      <div className="mx-1.5 h-4 w-px bg-border" />
      {headingBtn(
        t`Normal text`,
        <Pilcrow className="h-3.5 w-3.5" />,
        callCommand(turnIntoTextCommand.key),
        headingLevel === 0 && !codeBlock,
      )}
      {headingBtn(
        t`Heading 1`,
        <Heading1 className="h-3.5 w-3.5" />,
        callCommand(wrapInHeadingCommand.key, 1),
        headingLevel === 1,
      )}
      {headingBtn(
        t`Heading 2`,
        <Heading2 className="h-3.5 w-3.5" />,
        callCommand(wrapInHeadingCommand.key, 2),
        headingLevel === 2,
      )}
      {headingBtn(
        t`Heading 3`,
        <Heading3 className="h-3.5 w-3.5" />,
        callCommand(wrapInHeadingCommand.key, 3),
        headingLevel === 3,
      )}
      <div className="mx-1.5 h-4 w-px bg-border" />
      {headingBtn(
        t`Bullet list`,
        <List className="h-3.5 w-3.5" />,
        callCommand(wrapInBulletListCommand.key),
        bulletList,
      )}
      {headingBtn(
        t`Ordered list`,
        <ListOrdered className="h-3.5 w-3.5" />,
        callCommand(wrapInOrderedListCommand.key),
        orderedList,
      )}
      {headingBtn(
        t`Code block`,
        <SquareCode className="h-3.5 w-3.5" />,
        callCommand(createCodeBlockCommand.key),
        codeBlock,
      )}
      <FormatButton
        title={table ? t`In a table` : t`Insert table`}
        icon={<TableIcon className="h-3.5 w-3.5" />}
        active={table}
        testId="milkdown-toolbar-table"
        onMouseDown={(e) => {
          e.preventDefault();
          // Markdown tables don't nest: inside one, the button shows where you are, it inserts nothing.
          if (!table) act(callCommand(insertTableCommand.key, { row: 3, col: 3 }));
        }}
      />
      <div className="mx-1.5 h-4 w-px bg-border" />
      <FormatButton
        title={t`Left-to-right paragraph`}
        icon={<ChevronsRight className="h-3.5 w-3.5" />}
        active={bidiDir === 'ltr'}
        disabled={dirDisabled}
        testId="milkdown-toolbar-dir-ltr"
        onMouseDown={(e) => {
          e.preventDefault();
          if (!dirDisabled) onDirClick('ltr');
        }}
      />
      <FormatButton
        title={t`Right-to-left paragraph`}
        icon={<ChevronsLeft className="h-3.5 w-3.5" />}
        active={bidiDir === 'rtl'}
        disabled={dirDisabled}
        testId="milkdown-toolbar-dir-rtl"
        onMouseDown={(e) => {
          e.preventDefault();
          if (!dirDisabled) onDirClick('rtl');
        }}
      />
      <FormatButton
        title={t`Auto-detect direction from first strong character`}
        icon={<Languages className="h-3.5 w-3.5" />}
        active={bidiDir === 'auto'}
        disabled={dirDisabled}
        testId="milkdown-toolbar-dir-auto"
        onMouseDown={(e) => {
          e.preventDefault();
          if (!dirDisabled) onDirClick('auto');
        }}
      />
      <div className="mx-1.5 h-4 w-px bg-border" />
      {/*
        Alignment buttons use logical values (start/end/center/justify). The
        AlignLeft / AlignRight icons are physical and don't flip with text
        direction — but the *behavior* (`text-align: start|end`) always
        follows the paragraph's resolved direction. Matches Word's UX:
        users recognize the icons; under the hood, "start" sits on the
        right side in an RTL paragraph.
      */}
      <FormatButton
        title={t`Align start (left in LTR, right in RTL)`}
        icon={<AlignLeft className="h-3.5 w-3.5" />}
        active={bidiAlign === 'start'}
        disabled={alignDisabled}
        testId="milkdown-toolbar-align-start"
        onMouseDown={(e) => {
          e.preventDefault();
          if (!alignDisabled) onAlignClick('start');
        }}
      />
      <FormatButton
        title={t`Align center`}
        icon={<AlignCenter className="h-3.5 w-3.5" />}
        active={bidiAlign === 'center'}
        disabled={alignDisabled}
        testId="milkdown-toolbar-align-center"
        onMouseDown={(e) => {
          e.preventDefault();
          if (!alignDisabled) onAlignClick('center');
        }}
      />
      <FormatButton
        title={t`Align end (right in LTR, left in RTL)`}
        icon={<AlignRight className="h-3.5 w-3.5" />}
        active={bidiAlign === 'end'}
        disabled={alignDisabled}
        testId="milkdown-toolbar-align-end"
        onMouseDown={(e) => {
          e.preventDefault();
          if (!alignDisabled) onAlignClick('end');
        }}
      />
      <FormatButton
        title={t`Justify`}
        icon={<AlignJustify className="h-3.5 w-3.5" />}
        active={bidiAlign === 'justify'}
        disabled={alignDisabled}
        testId="milkdown-toolbar-align-justify"
        onMouseDown={(e) => {
          e.preventDefault();
          if (!alignDisabled) onAlignClick('justify');
        }}
      />
      {rightSlot && (
        <>
          <div className="mx-1.5 h-4 w-px bg-border" />
          {rightSlot}
        </>
      )}
    </div>
  );
}

// ── Selection toolbar popup ──────────────────────────────────────────────────

interface SelectionRect {
  top: number;
  left: number;
  width: number;
}

function computeSelectionRect(view: EditorView): SelectionRect | null {
  const { from, to, empty } = view.state.selection;
  if (empty) return null;
  try {
    const start = view.coordsAtPos(from);
    const end = view.coordsAtPos(to);
    const top = Math.min(start.top, end.top);
    const left = Math.min(start.left, end.left);
    const right = Math.max(start.right, end.right);
    return { top, left, width: right - left };
  } catch {
    return null;
  }
}

/**
 * Floating toolbar that appears above the current text selection.
 * Reuses TextFormatButtons (Bold/Italic/Code/Link/Tag) — same buttons as the
 * static toolbar's first cluster, same active state, same commands.
 */
function SelectionToolbar({
  rect,
  activeState,
  onRequestLink,
  onEditIntent,
  onRequestChange,
}: {
  rect: SelectionRect | null;
  activeState: ActiveState;
  onRequestLink: () => void;
  onEditIntent: () => void;
  onRequestChange?: () => void;
}) {
  const { t } = useLingui();
  if (!rect) return null;
  // Position the popup ~36px above the selection, flipping below if too close to top.
  const POPUP_HEIGHT = 36;
  const GAP = 8;
  const flipBelow = rect.top - POPUP_HEIGHT - GAP < 8;
  const top = flipBelow ? rect.top + 24 : rect.top - POPUP_HEIGHT - GAP;
  const left = rect.left + rect.width / 2;
  return (
    <div
      role="toolbar"
      aria-label={t`Selection toolbar`}
      data-testid="selection-toolbar"
      style={{
        position: 'fixed',
        top,
        left,
        transform: 'translateX(-50%)',
        zIndex: 50,
      }}
      className="flex items-center gap-0.5 rounded-md border border-border bg-popover p-1 shadow-md"
      onMouseDown={(e) => e.preventDefault()}
    >
      <TextFormatButtons activeState={activeState} onRequestLink={onRequestLink} onEditIntent={onEditIntent} />
      {onRequestChange && (
        <>
          <span className="mx-0.5 h-4 w-px bg-border" aria-hidden />
          <FormatButton
            title={t`Change this…`}
            icon={<WandSparkles className="h-3.5 w-3.5 text-primary" />}
            testId="selection-toolbar-change"
            onMouseDown={(e) => {
              e.preventDefault();
              onRequestChange();
            }}
          />
        </>
      )}
    </div>
  );
}

interface ChangeBoxState {
  rect: SelectionRect;
  quote: string;
  from: number;
  to: number;
}

/**
 * The instruction box the wand opens under the selection. It only queues:
 * Enter (or "Change now") queues it and runs the queue; "Add to changes" only
 * queues it. Esc cancels.
 */
function ChangeBox({
  state,
  onAdd,
  onClose,
}: {
  state: ChangeBoxState;
  onAdd: (instruction: string, runNow: boolean) => void;
  onClose: () => void;
}) {
  const { t } = useLingui();
  const [text, setText] = useState('');
  const submit = (runNow: boolean) => {
    const instruction = text.trim();
    if (instruction) onAdd(instruction, runNow);
  };
  const BOX_WIDTH = 420;
  const left = Math.max(8 + BOX_WIDTH / 2, state.rect.left + state.rect.width / 2);
  return (
    <div
      role="dialog"
      aria-label={t`Change this`}
      data-testid="change-this-box"
      style={{
        position: 'fixed',
        top: state.rect.top + 28,
        left,
        transform: 'translateX(-50%)',
        zIndex: 50,
        width: BOX_WIDTH,
      }}
      className="flex flex-col gap-2 rounded-md border border-border bg-popover p-2 shadow-md"
    >
      <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
        <WandSparkles className="h-3.5 w-3.5 text-primary" aria-hidden />
        {t`Change this…`}
      </div>
      <textarea
        autoFocus
        rows={2}
        value={text}
        data-testid="change-this-input"
        placeholder={t`What should change here?`}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Escape') {
            e.preventDefault();
            onClose();
          } else if (e.key === 'Enter' && !e.shiftKey) {
            e.preventDefault();
            submit(true);
          }
        }}
        className="w-full resize-none rounded-md border border-input bg-background px-2 py-1.5 text-sm text-foreground outline-none focus-visible:ring-1 focus-visible:ring-ring"
      />
      <div className="flex items-center justify-between">
        <div className="ms-auto flex items-center gap-1">
          <button
            type="button"
            onClick={onClose}
            className="rounded-md px-2 py-1 text-xs text-muted-foreground hover:bg-muted"
          >
            {t`Cancel`}
          </button>
          <button
            type="button"
            data-testid="change-this-add"
            disabled={!text.trim()}
            onClick={() => submit(false)}
            className="rounded-md border border-border px-2 py-1 text-xs hover:bg-muted disabled:opacity-50"
          >
            {t`Add to changes`}
          </button>
          <button
            type="button"
            data-testid="change-this-now"
            disabled={!text.trim()}
            onClick={() => submit(true)}
            className="rounded-md bg-primary px-2.5 py-1 text-xs font-medium text-primary-foreground disabled:opacity-50"
          >
            {t`Change now ↵`}
          </button>
        </div>
      </div>
    </div>
  );
}

// ── Editor inner ──────────────────────────────────────────────────────────────

/** Where the caret goes when the whole text is replaced: the same block, as far in. Left to itself it ends up in the last one, and a block with the caret in it shows its code. */
function sameCaret(was: ResolvedPos, doc: PMNode): Selection {
  const block = was.index(0);
  if (block >= doc.childCount) return Selection.atStart(doc);
  const within = Math.min(was.pos - was.posAtIndex(block, 0), doc.child(block).nodeSize - 1);
  return Selection.near(doc.resolve(doc.resolve(0).posAtIndex(block, 0) + within));
}

/** Reads the project's blocks for as long as it is rendered. */
function BlockFeed({ project, onRead }: { project: string | null; onRead: (index: BlockIndex | undefined) => void }) {
  const { data } = useBlocks({ project });
  useEffect(() => onRead(data), [data, onRead]);
  return null;
}

function MilkdownEditorInner({
  content,
  onChange,
  onUserEdit,
  editorMode,
  plugins,
  onActiveStateChange,
  onSelectionRectChange,
  onCursorLineChange,
  initialLine,
  direction,
  editorRef,
  changeMarks,
  commentLayer,
  projectId = null,
  docTags,
  onPickTag,
  onPickBlock,
  onTagMenu,
  onAskChat,
}: MilkdownEditorProps & {
  /** The menu that adds a tag to the text opened, or closed. */
  onTagMenu?: (open: boolean) => void;
  onPickTag?: FenceHostServices['pickTag'];
  onPickBlock: BlockLinks['pick'];
  onActiveStateChange?: (s: ActiveState) => void;
  onSelectionRectChange?: (r: SelectionRect | null) => void;
  editorRef?: React.MutableRefObject<Editor | null>;
}) {
  const isReadOnly = editorMode === 'view' || editorMode === 'review';
  const { navigation, currentDock } = useDockNavigation();

  /** The entity files are addressed through — the document's own compute node. */
  const docEntityTypeId = (): TypeId => VFSPath.parse(currentDock?.pointer ?? '').typeId ?? LOCAL_COMPUTE_NODE;

  const openMachinePath = (path: string, options?: { line?: number }) => {
    navigation.openMachinePath(path, docEntityTypeId(), options);
  };

  /*
   * Capabilities lent to fence renderers (see `plugins/fence-render/host-services`).
   * Held in a ref because the Milkdown editor is constructed once: the ctx slice
   * closes over this ref, so navigation and the active project stay current
   * without rebuilding the editor.
   *
   * `projectRootById` only answers for the project already in context. There is
   * no by-id project fetch in the SDK today (`Project` exposes `getProjectByPath`,
   * not a get-by-id), and firing a query per rendered block would be worse than
   * a clear "not open" reason on the button.
   */
  const hostServicesRef = useRef<FenceHostServices & { openBlock: BlockLinks['open'] }>({
    openBlock: () => {},
    openFile: () => {},
    previewFile: () => {},
    documentProjectRoot: () => null,
    projectRootById: () => null,
  });
  hostServicesRef.current = {
    // Renderers resolve to an ABSOLUTE MACHINE path; editor docks address files
    // as VFS paths (`compute_node-<id>/abs/path`). Converting here keeps that
    // convention at the app boundary instead of teaching every renderer about
    // compute nodes — without it the dock URL loses the entity prefix and the
    // code editor never resolves the file. The entity comes from the DOCUMENT's
    // own dock, so source opens on the compute node the doc is read on;
    // `LOCAL_COMPUTE_NODE` is only a fallback (it serializes to the `@local`
    // uname, which the code editor does not resolve to a filesystem).
    openFile: (path, options) => openMachinePath(path, options),
    previewFile: (path, options) => openFilePreview({ path, line: options?.line, typeId: docEntityTypeId() }),
    documentProjectRoot: () => projectRootOf(dataContext.project),
    projectRootById: (projectId) => (dataContext.project?.id === projectId ? projectRootOf(dataContext.project) : null),
    // The list there is everything with the tag; it opens on the docs that say something about it.
    openTag: (tag) =>
      navigation.openDock(DockPointer.forTagBrowser(tag, { type: 'statement_doc' }).withOption('project', projectId)),
    openBlock: (tag) => navigation.openDock(DockPointer.forBlockBrowser(tag).withOption('project', projectId)),
    askChat: onAskChat,
  };
  // The project's blocks are read while a card on screen shows links.
  const [showsLinks, setShowsLinks] = useState(false);
  const blocksRef = useRef<{ index?: BlockIndex; watchers: Set<() => void> }>({ watchers: new Set() });
  const onBlocksRead = useCallback((index: BlockIndex | undefined) => {
    blocksRef.current.index = index;
    blocksRef.current.watchers.forEach((redraw) => redraw());
  }, []);

  // The tags in the text, once there is one or one is being typed.
  const [tagged, setTagged] = useState<{ view: EditorView; place: TagPlace | null } | null>(null);
  const tagKeys: TypedTag['keys'] = useRef(null);

  const localRef = useRef<Editor | null>(null);
  const setEditor = (e: Editor | null) => {
    localRef.current = e;
    if (editorRef) editorRef.current = e;
  };

  // Strip HTML comments + rewrite [[wikilinks]] → markdown-link form so
  // CommonMark renders them as clickable anchors. Reverse on save.
  const displayContent = useMemo(() => toDisplay(content), [content]);
  const initialContentRef = useRef(displayContent);
  // Track the last markdown we emitted via onChange so we can tell user edits
  // apart from external content changes (e.g. file rewritten on disk).
  const lastEmittedRef = useRef(displayContent);
  // Live mirror of isReadOnly so ProseMirror's `editable` closure reads current value.
  const isReadOnlyRef = useRef(isReadOnly);
  isReadOnlyRef.current = isReadOnly;

  // Block-start-line table, kept in sync with the original `content` (body)
  // — Monaco shows body line numbers, so this stays body-relative.
  const blockLinesRef = useRef<number[]>(getBlockStartLines(content));
  useEffect(() => {
    blockLinesRef.current = getBlockStartLines(content);
  }, [content]);

  // Captured once at first render — initialLine is a "place caret here on mount"
  // signal, not a controlled prop. Later changes from the parent (which feeds
  // back the line we ourselves emitted) don't reapply.
  const initialLineRef = useRef(initialLine ?? null);
  const restoredRef = useRef(false);

  const onCursorLineChangeRef = useRef(onCursorLineChange);
  onCursorLineChangeRef.current = onCursorLineChange;
  const lastEmittedLineRef = useRef<number | null>(null);
  // Suppress emissions until the user actually interacts with the editor —
  // selectionUpdated fires once on mount (Milkdown initializes a default
  // selection at position 0), and we don't want that to drive the chat badge.
  // Programmatic caret restoration also marks this true so the badge survives
  // mode switches.
  const userInteractedRef = useRef(false);

  // Keep ref in sync so editor uses latest content when re-initialized (e.g. after save)
  useEffect(() => {
    initialContentRef.current = displayContent;
  }, [displayContent]);

  // The editor's own spelling of the content it was given: a file may spell the same text differently.
  const spelledRef = useRef<{ of: string; as: string } | null>(null);
  const emitRef = useRef<(ctx: Ctx, markdown: string) => void>(() => {});
  emitRef.current = (ctx, markdown) => {
    // Not an edit: the `trailing` plugin appends an empty paragraph on mount, which
    // serializes as one more newline. Emitting it made every opened document dirty, so
    // the next save of any field rewrote (and git auto-committed) an untouched body.
    const given = lastEmittedRef.current;
    if (markdown.trimEnd() === given.trimEnd()) return;
    // Nor is a difference in spelling alone (`* one` for `- one`): an unedited file is never rewritten.
    if (spelledRef.current?.of !== given) {
      const doc = ctx.get(parserCtx)(given);
      spelledRef.current = { of: given, as: doc ? ctx.get(serializerCtx)(doc) : given };
    }
    if (markdown.trimEnd() === spelledRef.current.as.trimEnd()) return;
    // Kept as it comes back in displayContent: the file spells a link its own way (`my_page` for `my\_page`),
    // and a difference there is someone else's edit.
    const source = toSource(markdown);
    lastEmittedRef.current = toDisplay(source);
    spelledRef.current = { of: lastEmittedRef.current, as: markdown };
    onChange?.(source);
  };

  const { get } = useEditor(
    (root) => {
      const editor = Editor.make();
      // On the hub a tag stays a link: it has no tag browser. First: Enter and the arrows are its menu's while it is open.
      if (dataContext.caps.localFiles) {
        const onTags = (view: EditorView, { wanted, place }: TagMentions) => {
          setTagged(wanted ? { view, place } : null);
          onTagMenu?.(!!place);
        };
        const onKey = (view: EditorView, event: KeyboardEvent) => {
          // A quick Enter can come before the menu is drawn for the last letter.
          flushSync(() => onTags(view, tagMentionsKey.getState(view.state)!));
          return !!tagKeys.current?.(event);
        };
        editor.use($prose(() => createTagMentionsPlugin(onTags, onKey)));
      }
      editor
        .config((ctx) => {
          ctx.set(rootCtx, root);
          ctx.set(defaultValueCtx, initialContentRef.current);
          ctx.update(remarkStringifyOptionsCtx, (prev) => tightLists(prev, sourceBullet(initialContentRef.current)));
          // Read-only modes disable editing but keep the DOM interactive
          // (anchors remain clickable, hover events still fire).
          // Register the grammars refractor's common bundle lacks. Must be
          // set before `prism` builds its decoration plugin.
          ctx.set(prismConfig.key, { configureRefractor });
          // Lend fence renderers the app capabilities they can't reach from a
          // NodeView. Backed by a ref so the values stay live for the life of
          // the editor rather than freezing at construction.
          ctx.set(fenceHostServicesCtx.key, {
            openFile: (path, options) => hostServicesRef.current.openFile(path, options),
            previewFile: (path, options) => hostServicesRef.current.previewFile(path, options),
            documentProjectRoot: () => hostServicesRef.current.documentProjectRoot(),
            projectRootById: (id) => hostServicesRef.current.projectRootById(id),
            // Tags are a desktop feature: the hub has no tag browser and no tag names to list.
            openTag: dataContext.caps.localFiles ? (tag) => hostServicesRef.current.openTag?.(tag) : undefined,
            pickTag: dataContext.caps.localFiles ? onPickTag : undefined,
            blocks: dataContext.caps.localFiles
              ? {
                  index: () => blocksRef.current.index,
                  watch: (redraw) => {
                    const { watchers } = blocksRef.current;
                    watchers.add(redraw);
                    setShowsLinks(true);
                    return () => {
                      watchers.delete(redraw);
                      setShowsLinks(watchers.size > 0);
                    };
                  },
                  open: (tag) => hostServicesRef.current.openBlock(tag),
                  pick: onPickBlock,
                }
              : undefined,
            get askChat() {
              return hostServicesRef.current.askChat;
            },
          });
          ctx.update(editorViewOptionsCtx, (prev) => ({
            ...prev,
            editable: () => !isReadOnlyRef.current,
          }));
          const lctx = ctx.get(listenerCtx);
          if (onChange) {
            lctx.markdownUpdated((ctx, markdown) => emitRef.current(ctx, markdown));
          }
          const notify = (ctx: Ctx) => {
            try {
              const view = ctx.get(editorViewCtx);
              onActiveStateChange?.(getActiveState(view.state));
              onSelectionRectChange?.(computeSelectionRect(view));
              const emit = onCursorLineChangeRef.current;
              if (emit && userInteractedRef.current) {
                const blockIdx = caretBlockIndex(view);
                if (blockIdx != null) {
                  const table = blockLinesRef.current;
                  const line = blockIdx < table.length ? table[blockIdx] : (table[table.length - 1] ?? 1);
                  if (line !== lastEmittedLineRef.current) {
                    lastEmittedLineRef.current = line;
                    emit(line);
                  }
                }
              }
            } catch {
              // view not ready during initialization
            }
          };
          // Fire on document changes — debounced 200ms so view.state is already updated
          lctx.updated((ctx) => notify(ctx));
          // selectionUpdated fires synchronously during apply (view.state is still old),
          // so defer by one tick to read the updated view.state
          lctx.selectionUpdated((ctx) => setTimeout(() => notify(ctx), 0));
        })
        .use(commonmark)
        .use(gfm)
        .use(tableBlock)
        .use(listener)
        .use(prism)
        .use(emoji)
        .use(history)
        .use(trailing)
        // Phase 3 of RTL/LTR support: extends paragraph + heading with `dir`
        // and `align` attrs, registers a remark transformer that lifts
        // `<p dir>` / `<h* dir>` HTML wrappers in source markdown into those
        // attrs, and re-emits the wrappers on serialize when attrs are
        // non-default. Default-attr nodes round-trip byte-identical to the
        // unmodified commonmark output.
        .use(bidiPlugins)
        // Renderable code fences (```mermaid → diagram) with a Render | Code
        // tab strip. Render-only: no schema, parser or serializer changes, so
        // fence markdown round-trips byte-identically.
        .use(fenceRenderPlugins)
        // Queued "change this" requests: highlight + numbered pin, display only.
        .use(changeMarksPlugin)
        .use(docTagsPlugin)
        // The doc's comment threads: highlight + a card slot after the block, display only.
        .use(commentWidgetsPlugin);

      // Register extra plugins (e.g. plan-note mark)
      if (plugins) {
        for (const plugin of plugins) {
          editor.use(plugin);
        }
      }

      return editor;
    },
    [onChange, onActiveStateChange, onSelectionRectChange, plugins],
  );

  useEffect(() => {
    if (get) {
      setEditor(get() ?? null);
    }
  }, [get]);

  // The listener reports an edit 200 ms late; an editor that closes sooner hands over its last
  // one here. A layout effect: it runs while the editor is still alive and before its owner saves.
  // Once, on close: `get` is new on every render, and handing over mid-life would make the content
  // on its way back from the previous edit look like someone else's, and write it over this one.
  const getRef = useRef(get);
  getRef.current = get;
  // Not `isReadOnly`: a switch to View makes the editor read-only just before it is replaced.
  const wasEditable = useRef(false);
  wasEditable.current ||= !isReadOnly;
  useLayoutEffect(
    () => () => {
      if (!wasEditable.current) return;
      try {
        getRef.current()?.action((ctx) => emitRef.current(ctx, ctx.get(serializerCtx)(ctx.get(editorViewCtx).state.doc)));
      } catch {
        // closed before it was ready: there is nothing to hand over
      }
    },
    [],
  );

  // Hand the queued change requests to the change-marks plugin whenever they
  // change, and once the editor instance is ready.
  const [instanceLoading, getInstance] = useInstance();
  useEffect(() => {
    if (instanceLoading) return;
    try {
      getInstance().action((ctx) => {
        const view = ctx.get(editorViewCtx);
        view.dispatch(view.state.tr.setMeta(changeMarksKey, changeMarks ?? []).setMeta('addToHistory', false));
      });
    } catch {
      // view not mounted yet — the next render with the instance retries
    }
  }, [instanceLoading, getInstance, changeMarks]);

  // The header's tag row, by value: a re-render with the same tags dispatches nothing.
  const docTag = docTags?.tag;
  const docDependsOn = (docTags?.dependsOn ?? []).join('\n');
  useEffect(() => {
    if (instanceLoading) return;
    try {
      getInstance().action((ctx) => {
        const view = ctx.get(editorViewCtx);
        const tags: DocTags = { tag: docTag, dependsOn: docDependsOn ? docDependsOn.split('\n') : [] };
        view.dispatch(view.state.tr.setMeta(docTagsKey, tags).setMeta('addToHistory', false));
      });
    } catch {
      // view not mounted yet — the next render with the instance retries
    }
  }, [instanceLoading, getInstance, docTag, docDependsOn]);

  const commentMarks = commentLayer?.marks;
  useEffect(() => {
    if (instanceLoading) return;
    try {
      getInstance().action((ctx) => {
        const view = ctx.get(editorViewCtx);
        view.dispatch(view.state.tr.setMeta(commentWidgetsKey, commentMarks ?? []).setMeta('addToHistory', false));
      });
    } catch {
      // view not mounted yet — the next render with the instance retries
    }
  }, [instanceLoading, getInstance, commentMarks]);

  // One-shot caret restoration: when the editor instance becomes available and
  // an `initialLine` was supplied at mount, place the caret at the start of the
  // top-level block whose start-line ≤ initialLine. Runs at most once per mount.
  useEffect(() => {
    if (restoredRef.current) return;
    const editor = get?.();
    if (!editor) return;
    const target = initialLineRef.current;
    if (target == null) {
      restoredRef.current = true;
      return;
    }
    try {
      editor.action((ctx) => {
        const view = ctx.get(editorViewCtx);
        const table = blockLinesRef.current;
        if (table.length === 0) return;
        let blockIdx = 0;
        for (let i = 0; i < table.length; i++) {
          if (table[i] <= target) blockIdx = i;
          else break;
        }
        const doc = view.state.doc;
        if (blockIdx >= doc.childCount) blockIdx = doc.childCount - 1;
        let pos = 0;
        for (let j = 0; j < blockIdx; j++) pos += doc.child(j).nodeSize;
        // Step inside the block (past its opening token) so the caret lands in content.
        pos += 1;
        const sel = TextSelection.create(doc, Math.min(pos, doc.content.size));
        view.dispatch(view.state.tr.setSelection(sel).scrollIntoView());
        lastEmittedLineRef.current = table[blockIdx];
        // Treat restoration as interaction so the badge persists across mode swaps.
        userInteractedRef.current = true;
      });
    } catch {
      // view not ready yet — try again on next render via the same guard
      return;
    }
    restoredRef.current = true;
  }, [get]);

  // Mark the editor as "user-interacted" on first real input so the chat-line
  // badge stays hidden until the user clicks/types. mousedown + keydown cover
  // both pointer and keyboard navigation.
  useEffect(() => {
    const editor = get?.();
    if (!editor) return;
    const onUser = () => {
      userInteractedRef.current = true;
    };
    const onKeyDown = (event: KeyboardEvent) => {
      onUser();
      if (event.isTrusted && !isReadOnlyRef.current && isEditingKey(event)) onUserEdit?.();
    };
    const onTrustedEditIntent = (event: Event) => {
      if (!event.isTrusted || isReadOnlyRef.current) return;
      onUserEdit?.();
    };
    let dom: HTMLElement | null = null;
    try {
      editor.action((ctx) => {
        const view = ctx.get(editorViewCtx);
        dom = view.dom;
        view.dom.addEventListener('mousedown', onUser);
        view.dom.addEventListener('keydown', onKeyDown);
        view.dom.addEventListener('beforeinput', onTrustedEditIntent, true);
        view.dom.addEventListener('paste', onTrustedEditIntent, true);
        view.dom.addEventListener('cut', onTrustedEditIntent, true);
        view.dom.addEventListener('drop', onTrustedEditIntent, true);
      });
    } catch {
      // view not ready yet
    }
    return () => {
      if (!dom) return;
      dom.removeEventListener('mousedown', onUser);
      dom.removeEventListener('keydown', onKeyDown);
      dom.removeEventListener('beforeinput', onTrustedEditIntent, true);
      dom.removeEventListener('paste', onTrustedEditIntent, true);
      dom.removeEventListener('cut', onTrustedEditIntent, true);
      dom.removeEventListener('drop', onTrustedEditIntent, true);
    };
  }, [get, onUserEdit]);

  // Toggle editable on mode change. setProps forces ProseMirror to re-read the
  // editable closure (which is backed by isReadOnlyRef) and update contenteditable.
  useEffect(() => {
    const editor = get?.();
    if (!editor) return;
    try {
      editor.action((ctx) => {
        const view = ctx.get(editorViewCtx);
        view.setProps({ editable: () => !isReadOnlyRef.current });
      });
    } catch {
      // view not ready yet — initial config already applied the correct value
    }
  }, [isReadOnly, get]);

  // Sync external content changes into the live ProseMirror doc.
  // useEditor's dep array doesn't include content, so without this the editor
  // keeps its initial state when the file is rewritten on disk.
  useEffect(() => {
    const editor = get?.();
    if (!editor) return;
    if (displayContent === lastEmittedRef.current) return;
    try {
      editor.action((ctx) => {
        const view = ctx.get(editorViewCtx);
        const parser = ctx.get(parserCtx);
        const newDoc = parser(displayContent);
        if (!newDoc) return;
        const { state } = view;
        const tr = state.tr.replaceWith(0, state.doc.content.size, newDoc.content);
        view.dispatch(tr.setSelection(sameCaret(state.selection.$head, tr.doc)));
      });
      lastEmittedRef.current = displayContent;
    } catch (err) {
      console.error('[MilkdownEditor] Failed to sync external content:', err);
    }
  }, [displayContent, get]);

  const wrapperRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const el = wrapperRef.current;
    if (!el) return;
    el.addEventListener('pointermove', keepTableHandlesReachable, true);
    return () => el.removeEventListener('pointermove', keepTableHandlesReachable, true);
  }, []);

  return (
    <div ref={wrapperRef} className="milkdown-editor-wrapper h-full" dir={direction}>
      <Milkdown />
      {showsLinks && <BlockFeed project={projectId} onRead={onBlocksRead} />}
      {tagged && <TagMentionMenu {...tagged} project={projectId} keys={tagKeys} onPick={() => onUserEdit?.()} />}
    </div>
  );
}

/** Scroll offsets by document, kept for the life of the page: the editor unmounts on a tab switch. */
const scrollOffsets = new Map<string, number>();

/**
 * Records `el`'s scroll offset under `key` and puts it back on mount. The
 * content renders after the first paint, so the offset is put back once reachable
 * and held while the page grows, until the person's next action or another scroll.
 * `elsewhere`: this visit opens at a block instead, so nothing is put back.
 */
export function useRememberedScroll(el: HTMLElement | null, key: string | undefined, elsewhere = false) {
  const goesElsewhere = useRef(elsewhere);
  goesElsewhere.current = elsewhere;
  useEffect(() => {
    if (!el || !key) return;
    let target = goesElsewhere.current ? 0 : (scrollOffsets.get(key) ?? 0);
    let content: Element | null = null;
    // Put it back, and again while the page settles: a block is drawn after the text, and one above moves the rest.
    const hold = () => {
      const scroller = docScroller(el);
      scroller.style.overflowAnchor = 'none'; // the browser would follow the text it sees now, not the offset
      if (scroller.scrollHeight - scroller.clientHeight >= target) scroller.scrollTop = target;
      const now = scroller.firstElementChild;
      if (now && now !== content) grown.observe((content = now));
    };
    const grown = new ResizeObserver(hold);
    const drawn = new MutationObserver(hold);
    const letGo = () => {
      target = 0;
      grown.disconnect();
      drawn.disconnect();
      stopWaiting();
      docScroller(el).style.overflowAnchor = '';
    };
    const stopWaiting = onNextAction(letGo);
    const onScroll = (e: Event) => {
      const scroller = docScroller(el);
      if (e.target !== scroller) return; // a wide table or code block, scrolled sideways
      if (target > 0) {
        // Our own, or cut short by a page not tall enough yet. Any other scroll (a link to a heading) wins.
        const reachable = scroller.scrollHeight - scroller.clientHeight >= target;
        if (!reachable || Math.abs(scroller.scrollTop - target) < 1) return;
        letGo();
      }
      scrollOffsets.set(key, scroller.scrollTop);
    };
    // Captured: a scroll event does not bubble, and the element that scrolls is made after `el`.
    el.addEventListener('scroll', onScroll, { passive: true, capture: true });
    if (target > 0) {
      drawn.observe(el, { childList: true, subtree: true });
      hold();
    } else letGo();
    return () => {
      el.removeEventListener('scroll', onScroll, { capture: true });
      letGo();
    };
  }, [el, key]);
}

export function MilkdownEditor({
  content,
  onChange,
  onUserEdit,
  editorMode = 'editor',
  plugins,
  onLinkClick,
  onRequestChange,
  changeMarks,
  commentLayer,
  editorRef: externalEditorRef,
  toolbarRight,
  toolbarPortalTarget,
  onCursorLineChange,
  initialLine,
  direction,
  projectId = null,
  docTags,
  onBlockTagChange,
  onBeforeTagRename,
  onAskChat,
  scrollKey,
  landAtTag,
  onLanded,
}: MilkdownEditorProps) {
  const isReadOnly = editorMode === 'view' || editorMode === 'review';
  const { navigation } = useDockNavigation();
  const [activeState, setActiveState] = useState<ActiveState>(EMPTY_ACTIVE);
  const [selectionRect, setSelectionRect] = useState<SelectionRect | null>(null);
  const [linkPopup, setLinkPopup] = useState<LinkPopupState | null>(null);
  const [changeBox, setChangeBox] = useState<ChangeBoxState | null>(null);
  const [tagPick, setTagPick] = useState<{ anchor: HTMLElement; tag: string; onPick: (tag: string) => void } | null>(null);
  const [tagMenuOpen, setTagMenuOpen] = useState(false);
  const [blockPick, setBlockPick] = useState<Omit<ComponentProps<typeof BlockSelector>, 'onClose'> | null>(null);
  const hideTimerRef = useRef<ReturnType<typeof setTimeout> | null>(null);
  const internalEditorRef = useRef<Editor | null>(null);
  const editorRef = externalEditorRef ?? internalEditorRef;
  const markEditIntent = useCallback(() => onUserEdit?.(), [onUserEdit]);

  useEffect(
    () => () => {
      if (hideTimerRef.current) clearTimeout(hideTimerRef.current);
    },
    [],
  );
  const [findOpen, setFindOpen] = useState(false);
  const [scrollEl, setScrollEl] = useState<HTMLDivElement | null>(null);
  useRememberedScroll(scrollEl, scrollKey, !!landAtTag);
  useLandAtTag(scrollEl, landAtTag, onLanded);
  const handleFindKey = useCallback((e: React.KeyboardEvent<HTMLDivElement>) => {
    if (!isFindShortcut(e)) return;
    e.preventDefault();
    e.stopPropagation();
    setFindOpen(true);
  }, []);
  const closeFind = useCallback(() => {
    setFindOpen(false);
    scrollEl?.querySelector<HTMLElement>('.ProseMirror')?.focus({ preventScroll: true });
  }, [scrollEl]);

  // Clear any open link popup when switching into view mode.
  useEffect(() => {
    if (editorMode === 'view') setLinkPopup(null);
  }, [editorMode]);

  const cancelHide = useCallback(() => {
    if (hideTimerRef.current) {
      clearTimeout(hideTimerRef.current);
      hideTimerRef.current = null;
    }
  }, []);

  const scheduleHide = useCallback(() => {
    cancelHide();
    hideTimerRef.current = setTimeout(() => {
      setLinkPopup((current) => (current?.mode === 'view' ? null : current));
    }, 300);
  }, [cancelHide]);

  const handleMouseOver = useCallback(
    (e: React.MouseEvent<HTMLDivElement>) => {
      // View mode is wiki-style: no hover popup, clicks open directly.
      if (editorMode === 'view') return;
      const anchor = (e.target as HTMLElement).closest('a') as HTMLElement | null;
      if (anchor && !anchor.querySelector('.tag-mention')) {
        const href = anchor.getAttribute('href');
        if (!href || href.startsWith('#')) return;
        cancelHide();
        setLinkPopup((current) => {
          if (current && current.mode !== 'view') return current; // don't override edit/new while user is typing
          return { mode: 'view', href, rect: anchor.getBoundingClientRect(), anchor };
        });
      } else {
        scheduleHide();
      }
    },
    [cancelHide, scheduleHide, editorMode],
  );

  // Intercept anchor clicks across all modes — wiki/internal hrefs (e.g.
  // /dock/assets/wiki/...) are SPA routes the browser can't resolve on its
  // own; default-navigation would land on a 404. ProseMirror's mousedown
  // already placed the caret by the time click fires, so editing isn't
  // broken; editing the link itself still goes through the hover popup.
  const handleContainerClick = useCallback(
    (e: React.MouseEvent<HTMLDivElement>) => {
      const anchor = (e.target as HTMLElement).closest('a') as HTMLElement | null;
      if (!anchor) return;
      const href = anchor.getAttribute('href');
      if (!href) return;
      e.preventDefault();
      e.stopPropagation();
      const tag = anchor.querySelector<HTMLElement>('.tag-mention')?.dataset.tag;
      if (tag) {
        navigation.openDock(DockPointer.forTagBrowser(tag).withOption('project', projectId));
      } else if (/^https?:\/\//.test(href)) {
        window.open(href, '_blank', 'noopener,noreferrer');
      } else {
        onLinkClick?.(href);
      }
    },
    [onLinkClick, navigation, projectId],
  );

  const handleOpenLink = useCallback(
    (href: string) => {
      setLinkPopup(null);
      cancelHide();
      if (/^https?:\/\//.test(href)) {
        window.open(href, '_blank', 'noopener,noreferrer');
      } else {
        onLinkClick?.(href);
      }
    },
    [onLinkClick, cancelHide],
  );

  const handleClosePopup = useCallback(() => {
    setLinkPopup(null);
    cancelHide();
  }, [cancelHide]);

  // Move from 'view' (hover) → 'edit' using the anchor DOM to resolve the doc range.
  const handleEditFromHover = useCallback(() => {
    setLinkPopup((current) => {
      if (!current || current.mode !== 'view') return current;
      const editor = editorRef.current;
      if (!editor) return current;
      let next: LinkPopupState | null = null;
      try {
        editor.action((ctx) => {
          const view = ctx.get(editorViewCtx);
          const linkType = linkSchema.type(ctx);
          const pos = posForAnchor(view, current.anchor);
          if (pos == null) return;
          const range = findLinkRangeAtPos(view.state, linkType, pos);
          if (!range) return;
          next = {
            mode: 'edit',
            rect: current.anchor.getBoundingClientRect(),
            href: range.href,
            range: { from: range.from, to: range.to },
          };
        });
      } catch {
        return current;
      }
      return next ?? current;
    });
  }, []);

  const handleRemoveFromHover = useCallback(() => {
    const current = linkPopup;
    if (!current || current.mode !== 'view') return;
    const editor = editorRef.current;
    if (!editor) return;
    try {
      editor.action((ctx) => {
        const view = ctx.get(editorViewCtx);
        const linkType = linkSchema.type(ctx);
        const pos = posForAnchor(view, current.anchor);
        if (pos == null) return;
        const range = findLinkRangeAtPos(view.state, linkType, pos);
        if (!range) return;
        markEditIntent();
        view.dispatch(view.state.tr.removeMark(range.from, range.to, linkType));
      });
    } catch {
      // ignore
    }
    setLinkPopup(null);
  }, [linkPopup, markEditIntent]);

  const handleApply = useCallback(
    (href: string) => {
      const current = linkPopup;
      if (!current || current.mode === 'view') return;
      const editor = editorRef.current;
      if (!editor) return;
      const { range } = current;
      try {
        editor.action((ctx) => {
          const view = ctx.get(editorViewCtx);
          const linkType = linkSchema.type(ctx);
          const tr = view.state.tr;
          tr.removeMark(range.from, range.to, linkType);
          if (href) tr.addMark(range.from, range.to, linkType.create({ href }));
          markEditIntent();
          view.dispatch(tr);
        });
      } catch {
        // ignore
      }
      setLinkPopup(null);
    },
    [linkPopup, markEditIntent],
  );

  // Toolbar "Link" clicked — open in 'edit' (if cursor in a link) or 'new' (if selection non-empty).
  const handleRequestLink = useCallback(() => {
    const editor = editorRef.current;
    if (!editor) return;
    let next: LinkPopupState | null = null;
    try {
      editor.action((ctx) => {
        const view = ctx.get(editorViewCtx);
        const { state } = view;
        const linkType = linkSchema.type(ctx);
        const { from, to, empty } = state.selection;
        const existing = findLinkRangeAtPos(state, linkType, from);
        const makeRect = (a: number, b: number): DOMRect => {
          const start = view.coordsAtPos(a);
          const end = view.coordsAtPos(b);
          const left = Math.min(start.left, end.left);
          const top = Math.min(start.top, end.top);
          const right = Math.max(start.right, end.right);
          const bottom = Math.max(start.bottom, end.bottom);
          return new DOMRect(left, top, right - left, bottom - top);
        };
        if (existing) {
          next = {
            mode: 'edit',
            rect: makeRect(existing.from, existing.to),
            href: existing.href,
            range: { from: existing.from, to: existing.to },
          };
          return;
        }
        if (empty) return;
        next = {
          mode: 'new',
          rect: makeRect(from, to),
          href: '',
          range: { from, to },
        };
      });
    } catch {
      return;
    }
    if (next) setLinkPopup(next);
  }, []);

  // Wand clicked — capture the selection now; the box keeps it while focus moves to the input.
  const handleRequestChange = useCallback(() => {
    const editor = editorRef.current;
    if (!editor) return;
    let next: ChangeBoxState | null = null;
    try {
      editor.action((ctx) => {
        const view = ctx.get(editorViewCtx);
        const rect = computeSelectionRect(view);
        const { from, to, empty } = view.state.selection;
        if (empty || !rect) return;
        const quote = view.state.doc.textBetween(from, to, '\n').trim();
        if (quote) next = { rect, quote, from, to };
      });
    } catch {
      return;
    }
    if (next) setChangeBox(next);
  }, [editorRef]);

  // Box closed (added or cancelled): put the caret after the selection, so the
  // stale selection toolbar does not linger over text that no longer looks selected.
  const closeChangeBox = useCallback(() => {
    const box = changeBox;
    setChangeBox(null);
    const editor = editorRef.current;
    if (!box || !editor) return;
    try {
      editor.action((ctx) => {
        const view = ctx.get(editorViewCtx);
        const pos = Math.min(box.to, view.state.doc.content.size);
        view.dispatch(view.state.tr.setSelection(TextSelection.create(view.state.doc, pos)));
        view.focus();
      });
    } catch {
      // the doc changed under the box — nothing to restore
    }
  }, [changeBox, editorRef]);

  const handleAddChange = useCallback(
    (instruction: string, runNow: boolean) => {
      const box = changeBox;
      closeChangeBox();
      if (box) onRequestChange?.({ quote: box.quote, from: box.from, to: box.to, instruction }, { runNow });
    },
    [changeBox, closeChangeBox, onRequestChange],
  );

  const formattingToolbar = (
    <MilkdownToolbar
      activeState={activeState}
      onRequestLink={handleRequestLink}
      onEditIntent={markEditIntent}
      rightSlot={toolbarRight}
      embedded={toolbarPortalTarget !== undefined}
    />
  );

  return (
    <MilkdownProvider>
      <div
        className="relative flex h-full flex-col overflow-hidden outline-none"
        tabIndex={-1}
        onKeyDownCapture={handleFindKey}
      >
        {!isReadOnly && toolbarPortalTarget === undefined && formattingToolbar}
        {findOpen && <MarkdownFindBar root={scrollEl} onClose={closeFind} />}
        <div
          ref={setScrollEl}
          className="min-h-0 flex-1 overflow-auto"
          onMouseOver={handleMouseOver}
          onMouseLeave={scheduleHide}
          onClickCapture={handleContainerClick}
        >
          <MilkdownEditorInner
            content={content}
            onChange={onChange}
            onUserEdit={onUserEdit}
            editorMode={editorMode}
            plugins={plugins}
            onActiveStateChange={setActiveState}
            onSelectionRectChange={setSelectionRect}
            editorRef={editorRef}
            onCursorLineChange={onCursorLineChange}
            initialLine={initialLine}
            direction={direction}
            changeMarks={changeMarks}
            commentLayer={commentLayer}
            projectId={projectId}
            docTags={docTags}
            onAskChat={onAskChat}
            onTagMenu={setTagMenuOpen}
            onPickTag={
              onBlockTagChange &&
              ((anchor, tag, onPick) =>
                setTagPick((open) => (open?.anchor === anchor ? null : { anchor, tag, onPick })))
            }
            onPickBlock={(anchor, tag, chosen, onPick) =>
              setBlockPick((open) => (open?.anchor === anchor ? null : { anchor, tag, chosen, onPick }))
            }
          />
        </div>
      </div>
      {!isReadOnly && toolbarPortalTarget ? createPortal(formattingToolbar, toolbarPortalTarget) : null}
      {commentLayer?.marks.map((m) => createPortal(commentLayer.renderCard(m.id), commentSlot(m.id), m.id))}
      {!isReadOnly && !linkPopup && !changeBox && !tagMenuOpen && (
        <SelectionToolbar
          rect={selectionRect}
          activeState={activeState}
          onRequestLink={handleRequestLink}
          onEditIntent={markEditIntent}
          onRequestChange={onRequestChange ? handleRequestChange : undefined}
        />
      )}
      {changeBox && !isReadOnly && <ChangeBox state={changeBox} onAdd={handleAddChange} onClose={closeChangeBox} />}
      {tagPick && !isReadOnly && (
        <QuickTagAt
          anchor={tagPick.anchor}
          project={projectId}
          noMessageTags={!!projectId}
          value={tagPick.tag}
          onPick={(tag) => {
            tagPick.onPick(tag);
            onBlockTagChange?.(tagPick.tag, tag);
            markEditIntent();
          }}
          beforeRename={onBeforeTagRename}
          onClose={() => setTagPick(null)}
        />
      )}
      {blockPick && !isReadOnly && (
        <BlockSelector
          {...blockPick}
          project={projectId}
          onPick={(tag) => {
            markEditIntent(); // before the edit: the menu is outside the document
            blockPick.onPick(tag);
          }}
          onClose={() => setBlockPick(null)}
        />
      )}
      {linkPopup && (
        <LinkPopup
          state={linkPopup}
          onOpen={handleOpenLink}
          onEdit={handleEditFromHover}
          onApply={handleApply}
          onRemove={handleRemoveFromHover}
          onClose={handleClosePopup}
          onMouseEnter={linkPopup.mode === 'view' ? cancelHide : undefined}
          onMouseLeave={linkPopup.mode === 'view' ? scheduleHide : undefined}
        />
      )}
    </MilkdownProvider>
  );
}
