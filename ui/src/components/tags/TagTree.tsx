import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { Plus, TriangleAlert } from 'lucide-react';
import { Button } from '@src/components/ui/button';
import { writeBrowseableDrag } from '@src/components/browseable-tree/drag';
import { ConfirmDialog } from '@src/components/ui/confirm-dialog';
import { errorMessage } from '@src/lib/error-message';
import { cn } from '@src/lib/utils';
import { humanizeType } from '@src/utils/humanize';
import { tagIsWithin } from '@sdk/tags/grammar';
import { TagError } from './quick/TagError';
import { RenamePlaces, TagMark, type TagDraft } from './quick/TagEditForm';
import { leaf, searchKey, type TagIndex } from './tag-browser-model';
import { StreamInboxSearch, number } from './tag-browser-parts';
import './TagTree.css';

const ROW_HEIGHT = 30;
const MARGIN = 6;

/** The classifier has only the name of a tag with no description to go by. */
export function NoDescription({ short }: { short?: boolean }) {
  const { t } = useLingui();
  const text = t`Tags without a description have more errors`;
  return (
    <span
      role="img"
      aria-label={text}
      title={text}
      className="inline-flex shrink-0 items-center gap-1 text-xs"
      data-testid="stream-inbox-tag-no-description"
    >
      <TriangleAlert className="size-3 shrink-0 text-amber-600 dark:text-amber-400" />
      {!short && text}
    </span>
  );
}

/** Moving a tag under another, with all that is under it. */
export interface TagMoves {
  /** The project the names are written in. */
  project?: string | null;
  /** Whether the tag can move now. */
  can: (name: string) => boolean;
  /** Whether `name` cannot be called `next`, though the tree has no such tag. */
  taken?: (next: string, name: string) => boolean;
  /** `saved`: its new name goes everywhere the tag is used, so the tree asks before it calls `run`. */
  plan: (name: string, next: string) => { saved: boolean; run: () => Promise<unknown> };
}
type Move = { name: string; next: string; run: () => Promise<unknown>; error?: string };

type TreeProps = {
  index: TagIndex;
  root: string;
  rows: { name: string; depth: number }[];
  selected: string | null;
  /** The selected tag as it is being edited. */
  draft?: TagDraft | null;
  query: string;
  onQuery: (query: string) => void;
  onSelect: (name: string) => void;
  onAdd: (name: string) => void;
  adding: string | null;
  /** What a row says beside the tag's count. */
  badge?: (name: string) => ReactNode;
  rowClass?: (name: string) => string;
  /** In the place of a row's mark: what one click does with the tag. */
  quick?: (name: string) => ReactNode;
  /** A row can be dropped on another. */
  moves?: TagMoves;
  /** The name field, under the tag `adding` names. */
  children: ReactNode;
};

/** The tags under `root`, with their counts: search them, pick one, or add one under any of them. */
export function TagTree({
  index,
  root,
  rows,
  selected,
  draft,
  query,
  onQuery,
  onSelect,
  onAdd,
  adding,
  badge,
  rowClass,
  quick,
  moves,
  children,
}: TreeProps) {
  const { t } = useLingui();
  const list = useRef<HTMLUListElement>(null);
  const term = searchKey(query);
  const entries = useMemo(() => {
    const all = [{ name: root, depth: -1 }, ...rows];
    return term ? all.filter(({ name }) => index.tags.get(name === root ? '' : name)!.search.includes(term)) : all;
  }, [root, rows, index, term]);

  // Both modes can contain tens of thousands of tags. Keep the tree's DOM proportional to its viewport.
  const reveal = adding ?? selected;
  const row = useMemo(() => entries.findIndex(({ name }) => name === reveal), [entries, reveal]);
  const [first, setFirst] = useState(0);
  const [size, setSize] = useState(24);
  const start = Math.max(0, Math.min(first, entries.length - size) - MARGIN);
  const end = Math.min(entries.length, first + size + MARGIN);
  useLayoutEffect(() => {
    const el = list.current!;
    const observer = new ResizeObserver(() => setSize(Math.ceil(el.clientHeight / ROW_HEIGHT)));
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  useLayoutEffect(() => {
    const el = list.current!;
    const top = row * ROW_HEIGHT;
    if (row < 0) el.scrollTop = 0;
    else if (top < el.scrollTop || top + ROW_HEIGHT > el.scrollTop + el.clientHeight) {
      el.scrollTop = Math.max(0, top - el.clientHeight / 2);
    }
    setFirst(Math.floor(el.scrollTop / ROW_HEIGHT));
  }, [row, term, reveal, size]);

  useEffect(() => {
    function search(e: KeyboardEvent) {
      const el = e.target as HTMLElement;
      const host = list.current?.closest('.tag-browser');
      if (e.key !== '/' || e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey || !host) return;
      if ((el !== document.body && !host.contains(el)) || el.closest('input, textarea, select')) return;
      e.preventDefault();
      host.querySelector<HTMLInputElement>('.tb-search input')?.focus();
    }
    document.addEventListener('keydown', search);
    return () => document.removeEventListener('keydown', search);
  }, []);

  // ── drag a tag onto another ──
  const [drag, setDrag] = useState<{ name: string; over?: string } | null>(null);
  const [asking, setAsking] = useState<Move | null>(null);
  const [moving, setMoving] = useState<string | null>(null);
  // The dragged row stays in the page when it scrolls out of sight: the browser drops one that is gone.
  const held = drag ? entries.findIndex(({ name }) => name === drag.name) : -1;
  const away = held >= 0 && (held < start || held >= end);
  const shown = entries.slice(start, end);
  if (away) shown.splice(held < start ? 0 : shown.length, 0, entries[held]);
  /** The name the dragged tag gets under `parent`; null where it cannot go. */
  const landing = (parent: string) => {
    if (held < 0 || tagIsWithin(parent, drag!.name)) return null;
    const next = tagUnder(parent, leaf(drag!.name));
    return index.tags.has(next) || moves!.taken?.(next, drag!.name) ? null : next;
  };
  async function run(move: Move) {
    setMoving(move.name);
    try {
      await move.run();
    } catch (e) {
      setAsking({ ...move, error: errorMessage(e, t`Could not save tag`) }); // the same move again finishes it
    } finally {
      setMoving(null);
    }
  }

  return (
    <div className="tag-tree" data-testid="stream-inbox-tags-tree">
      <StreamInboxSearch query={query} onChange={onQuery} />
      {!entries.length && (
        <p>
          <Trans>No matching tags</Trans>
        </p>
      )}
      <ul ref={list} onScroll={(e) => setFirst(Math.floor(e.currentTarget.scrollTop / ROW_HEIGHT))}>
        {!!start && <li aria-hidden style={{ height: start * ROW_HEIGHT }} />}
        {shown.map(({ name, depth }) => {
          const tag = index.tags.get(name === root ? '' : name)!;
          const active = name === selected;
          const preview = active && draft;
          const label = tag.label || t`All tags`;
          const mark = quick?.(name);
          return (
            <li
              key={name}
              hidden={away && name === drag?.name}
              style={{ marginInlineStart: depth < 0 ? 0 : Math.min(12 + depth * 16, 72) }}
            >
              <div
                className={cn('tag-tree-row', rowClass?.(name))}
                data-depth={depth}
                data-selected={active}
                data-drop={drag?.over === name || undefined}
                data-moving={moving === name || undefined}
                style={{ height: ROW_HEIGHT }}
                draggable={!!moves && name !== root}
                onDragStart={(e) => {
                  if (moving || !moves!.can(name)) return e.preventDefault();
                  writeBrowseableDrag(e, { kind: 'tag', id: name, label: name });
                  setDrag({ name });
                }}
                onDragEnd={() => setDrag(null)}
                onDragOver={(e) => {
                  if (landing(name) === null) return;
                  e.preventDefault();
                  e.dataTransfer.dropEffect = 'move';
                  if (drag!.over !== name) setDrag({ ...drag!, over: name });
                }}
                onDragLeave={(e) => {
                  if (drag && !e.currentTarget.contains(e.relatedTarget as Node | null)) setDrag({ name: drag.name });
                }}
                onDrop={(e) => {
                  const next = landing(name);
                  if (next === null) return;
                  e.preventDefault();
                  setDrag(null);
                  const { saved, run: go } = moves!.plan(drag!.name, next);
                  const move = { name: drag!.name, next, run: go };
                  if (saved) setAsking(move);
                  else void run(move);
                }}
              >
                <button
                  aria-current={active || undefined}
                  title={name}
                  data-testid={`stream-inbox-tag-row-${name}`}
                  onClick={() => onSelect(name)}
                  onKeyDown={(e) => {
                    if (e.key !== 'ArrowDown' && e.key !== 'ArrowUp') return;
                    e.preventDefault();
                    const row = e.currentTarget.closest('li')!;
                    const next = e.key === 'ArrowDown' ? row.nextElementSibling : row.previousElementSibling;
                    next?.querySelector('button')?.focus();
                  }}
                >
                  {!mark && <TagMark tag={preview || tag} />}
                  <span className="truncate">{preview ? preview.title || humanizeType(leaf(name)) : label}</span>
                  {name !== root && tag.entityId && !(preview || tag).description.trim() && <NoDescription short />}
                  {badge?.(name)}
                  <small>{number(tag.items.size)}</small>
                </button>
                {mark}
                <button
                  aria-label={t`Add a tag under ${name || label}`}
                  data-testid={`stream-inbox-tag-add-${name}`}
                  onClick={() => onAdd(name)}
                >
                  <Plus />
                </button>
              </div>
              {adding === name && children}
            </li>
          );
        })}
        {end < entries.length && <li aria-hidden style={{ height: (entries.length - end) * ROW_HEIGHT }} />}
      </ul>
      {asking && (
        <ConfirmDialog
          open
          onOpenChange={() => setAsking(null)}
          testId="tag-move-confirm"
          title={t`Move tag`}
          description={t`${asking.name} becomes ${asking.next}, with everything under it.`}
          confirmLabel={t`Move`}
          cancelLabel={t`Cancel`}
          onConfirm={() => void run(asking)}
        >
          <div className="text-sm text-muted-foreground">
            <RenamePlaces name={asking.name} project={moves?.project} />
          </div>
          <TagError error={asking.error} />
        </ConfirmDialog>
      )}
    </div>
  );
}

/** The name of the tag typed as `text` under `parent`; '' while there is none. */
export const tagUnder = (parent: string, text: string) =>
  text.trim() &&
  (parent && `${parent}.`) +
    text
      .trim()
      .toLowerCase()
      .replace(/[^a-z0-9_-]+/g, '-');

/** Names a new tag, in the tree under the tag it goes under. */
export function AddTagForm({
  name,
  text,
  onText,
  onAdd,
  onCancel,
  saving,
  error,
}: {
  /** The whole name it will have (`tagUnder`). */
  name: string;
  text: string;
  onText: (text: string) => void;
  onAdd: () => void;
  onCancel: () => void;
  saving?: boolean;
  /** Why it cannot have this name. */
  error?: string;
}) {
  const { t } = useLingui();
  const blocked = !name || saving || !!error;
  return (
    <form
      className="flex flex-wrap items-center gap-1.5 py-1"
      style={{ marginInlineStart: 20 }}
      onSubmit={(e) => {
        e.preventDefault();
        if (!blocked) onAdd();
      }}
    >
      <input
        autoFocus
        value={text}
        onChange={(e) => onText(e.target.value)}
        data-testid="stream-inbox-tag-child-name"
        placeholder={t`Name`}
        className="w-28 rounded border border-input bg-background px-2 py-1 text-xs"
      />
      <Button type="submit" size="sm" disabled={blocked} data-testid="stream-inbox-tag-child-save">
        <Trans>Add</Trans>
      </Button>
      <Button type="button" size="sm" variant="ghost" onClick={onCancel}>
        <Trans>Cancel</Trans>
      </Button>
      {name && <span className="w-full text-xs text-muted-foreground">{name}</span>}
      <TagError className="w-full" error={error} />
    </form>
  );
}

/** Asks before a tag is deleted. `description` is for a place where a delete does something else. */
export function DeleteTagDialog({
  open,
  description,
  onClose,
  onDelete,
}: {
  open: boolean;
  description?: string;
  onClose: () => void;
  onDelete: () => void;
}) {
  const { t } = useLingui();
  return (
    <ConfirmDialog
      open={open}
      onOpenChange={(isOpen) => {
        if (!isOpen) onClose();
      }}
      testId="stream-inbox-tag-delete-confirm"
      variant="destructive"
      confirmLabel={t`Delete`}
      title={t`Delete tag`}
      description={description ?? t`Remove this tag's assignments and disable matching automations. Messages are kept.`}
      onConfirm={onDelete}
    />
  );
}
