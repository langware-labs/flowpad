import { useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { Check, ChevronDown, Plus, TriangleAlert, X } from 'lucide-react';
import { ColorPicker } from '@src/components/ui/color-picker';
import { IconGrid } from '@src/components/ui/icon-picker';
import { Popover, PopoverClose, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { lucideByName } from '@src/lib/lucide-by-name';
import { humanizeType } from '@src/utils/humanize';
import { MakeTagIcon, TagDescription, TagMark, TagTitle, type TagDraft } from './quick/TagEditForm';
import { leaf, searchKey, type TagIndex } from './tag-browser-model';
import { StreamInboxSearch, number } from './tag-browser-parts';
import './StreamInboxTagEditor.css';

const ROW_HEIGHT = 30;
const MARGIN = 6;

/** The classifier has only the name of a tag with no description to go by. */
function NoDescription({ short }: { short?: boolean }) {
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

type TreeProps = {
  index: TagIndex;
  root: string;
  rows: { name: string; depth: number }[];
  selected: string | null;
  draft: TagDraft | null;
  query: string;
  onQuery: (query: string) => void;
  onSelect: (name: string) => void;
  onAdd: (name: string) => void;
  adding: string | null;
  children: ReactNode;
};

export function StreamInboxTagTree({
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
      const host = list.current?.closest('.stream-inbox-tags');
      if (e.key !== '/' || e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey || !host) return;
      if ((el !== document.body && !host.contains(el)) || el.closest('input, textarea, select')) return;
      e.preventDefault();
      host.querySelector<HTMLInputElement>('.tb-search input')?.focus();
    }
    document.addEventListener('keydown', search);
    return () => document.removeEventListener('keydown', search);
  }, []);

  return (
    <div className="stream-inbox-tag-tree" data-testid="stream-inbox-tags-tree">
      <StreamInboxSearch query={query} onChange={onQuery} />
      {!entries.length && (
        <p>
          <Trans>No matching tags</Trans>
        </p>
      )}
      <ul ref={list} onScroll={(e) => setFirst(Math.floor(e.currentTarget.scrollTop / ROW_HEIGHT))}>
        {!!start && <li aria-hidden style={{ height: start * ROW_HEIGHT }} />}
        {entries.slice(start, end).map(({ name, depth }) => {
          const tag = index.tags.get(name === root ? '' : name)!;
          const active = name === selected;
          const preview = active && draft;
          return (
            <li key={name} style={{ marginInlineStart: depth < 0 ? 0 : Math.min(12 + depth * 16, 72) }}>
              <div
                className="stream-inbox-tag-row"
                data-depth={depth}
                data-selected={active}
                style={{ height: ROW_HEIGHT }}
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
                  <TagMark tag={preview || tag} />
                  <span className="truncate">{preview ? preview.title || humanizeType(leaf(name)) : tag.label}</span>
                  {name !== root && tag.entityId && !(preview || tag).description.trim() && <NoDescription short />}
                  <small>{number(tag.items.size)}</small>
                </button>
                <button
                  aria-label={t`Add a tag under ${name}`}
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
    </div>
  );
}

const palette = [
  { token: 'Blue', hex: '#3b82f6' },
  { token: 'Violet', hex: '#8b5cf6' },
  { token: 'Pink', hex: '#db2777' },
  { token: 'Red', hex: '#ef4444' },
  { token: 'Orange', hex: '#f97316' },
  { token: 'Amber', hex: '#eab308' },
  { token: 'Green', hex: '#22c55e' },
  { token: 'Teal', hex: '#14b8a6' },
  { token: 'Gray', hex: '#a1a1aa' },
];

function Badge({ name }: { name: string }) {
  const Icon = lucideByName(name);
  return (
    <>
      <Icon className="size-4" />
      {leaf(name)
        .replaceAll('-', ' ')
        .replace(/([a-z])([A-Z])/g, (_, a, b) => a + ' ' + b.toLowerCase())}
    </>
  );
}

type EditorProps = {
  name: string;
  /** The tag's row; absent before its first save. */
  id?: string;
  /** The classifier can put messages on it. */
  classified: boolean;
  draft: TagDraft;
  onChange: (next: TagDraft) => void;
  picking: boolean;
  onPicking: (open: boolean) => void;
  editable: boolean;
  dirty: boolean;
  saving: boolean;
  saved: boolean;
  onSave: () => void;
  onCancel: () => void;
  menu: ReactNode;
};

export function StreamInboxTagEditor({
  name,
  id,
  classified,
  draft,
  onChange,
  picking,
  onPicking,
  editable,
  dirty,
  saving,
  saved,
  onSave,
  onCancel,
  menu,
}: EditorProps) {
  const { t } = useLingui();
  return (
    <form
      className="stream-inbox-tag-editor"
      data-testid="stream-inbox-tag-editor"
      onSubmit={(e) => {
        e.preventDefault();
        if (dirty && !saving && !picking) onSave();
      }}
    >
      <div className="flex items-center gap-4">
        <TagMark tag={draft} />
        <div className="min-w-0 flex-1">
          <TagTitle
            readOnly={!editable || saving}
            draft={draft}
            onChange={onChange}
            fallback={humanizeType(leaf(name))}
            testId="stream-inbox-tag-title"
          />
          <code dir="ltr" data-testid="stream-inbox-tag-path">
            {name}
          </code>
          {dirty && (
            <span className="ms-1 text-primary" data-testid="stream-inbox-tag-unsaved">
              ●
            </span>
          )}
          {classified && !draft.description.trim() && (
            <div className="mt-1">
              <NoDescription />
            </div>
          )}
        </div>
        {menu}
      </div>
      <fieldset className="stream-inbox-tag-appearance" disabled={!editable || saving}>
        <div className="flex flex-wrap items-center gap-3">
          <span>
            <Trans>Color</Trans>
          </span>
          <div className="flex items-center gap-2" style={{ color: draft.color ?? undefined }}>
            <ColorPicker
              size="sm"
              value={draft.color}
              onChange={(color) => onChange({ ...draft, color })}
              allowNone={false}
              palette={palette}
            />
            <label data-custom={!!draft.color && palette.every(({ hex }) => hex !== draft.color)}>
              <input
                type="color"
                aria-label={t`Custom color`}
                data-testid="stream-inbox-tag-color"
                value={draft.color || palette[0].hex}
                onChange={(e) => onChange({ ...draft, color: e.target.value })}
              />
            </label>
          </div>
        </div>
        <div className="flex items-center gap-3">
          <span>
            <Trans>Icon</Trans>
          </span>
          <Popover open={picking} onOpenChange={onPicking}>
            <PopoverTrigger data-testid="stream-inbox-tag-icon" aria-label={t`Icon`}>
              {draft.iconKey ? (
                <Badge name={draft.iconKey} />
              ) : (
                <>
                  <Plus />
                  <Trans>Choose icon</Trans>
                </>
              )}
              <ChevronDown />
            </PopoverTrigger>
            <PopoverContent
              align="end"
              sideOffset={8}
              className="w-[316px] space-y-3 rounded-xl p-3"
              aria-label={t`Choose an icon`}
            >
              <h3 className="text-sm font-semibold">
                <Trans>Icon</Trans>
              </h3>
              <IconGrid
                value={draft.iconKey}
                onChange={(iconKey) => {
                  onChange({ ...draft, iconKey });
                  onPicking(false);
                }}
                action={<MakeTagIcon id={id} dirty={dirty} />}
              />
              <PopoverClose aria-label={t`Cancel`} className="absolute end-3 top-0">
                <X className="size-4" />
              </PopoverClose>
            </PopoverContent>
          </Popover>
        </div>
      </fieldset>
      <TagDescription
        readOnly={!editable || saving}
        asks={t`When does a message belong here?`}
        draft={draft}
        onChange={onChange}
        testId="stream-inbox-tag-description"
      />
      <div className="mt-3.5 flex items-center gap-2">
        <button type="submit" disabled={!dirty || saving} data-testid="stream-inbox-tag-save">
          <Trans>Save</Trans>
        </button>
        {dirty && (
          <button type="button" disabled={saving} onClick={onCancel} data-testid="stream-inbox-tag-cancel">
            <Trans>Cancel</Trans>
          </button>
        )}
        {saved && !dirty && (
          <span
            role="status"
            className="flex items-center gap-1 text-xs text-emerald-700 dark:text-emerald-400"
            data-testid="stream-inbox-tag-saved"
          >
            <Check />
            <Trans>Saved</Trans>
          </span>
        )}
      </div>
    </form>
  );
}
