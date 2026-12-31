import { useEffect, useId, useImperativeHandle, useMemo, useRef, useState, type ComponentProps, type MutableRefObject, type ReactElement } from 'react';
import { Plural, Trans, useLingui } from '@lingui/react/macro';
import { useMutation } from '@tanstack/react-query';
import { Check, CornerDownLeft, Loader2, Pencil, Plus } from 'lucide-react';
import { toTag } from '@sdk';
import { isTagEditable, Tag } from '@sdk/entities/tag';
import { useTags } from '@sdk/react/hooks';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { cn } from '@src/lib/utils';
import { PopoverAt, type PopoverPlace } from './PopoverAt';
import { POPOVER_ROOM } from './popover-room';
import { quickTagRows, type QuickTagList } from './quick-tag-rows';
import { TagEditForm } from './TagEditForm';
import { TagError } from './TagError';
import { TagStatusBadge } from './TagStatusBadge';
import './quick-tag.css';

export interface QuickTagProps {
  /** The project the thing is in: whose tags these are. Absent: the person's own. */
  project?: string | null;
  /** The branch this place picks from; absent, all of them. */
  root?: string;
  /** To find things by: the tags of all projects, and none is made. */
  everywhere?: boolean;
  /** The known tags that can be put here; null until they are read. Absent, all of them. */
  usable?: ReadonlySet<string> | null;
  /** Leave out the tags for messages: they are the person's own, and a project's document never means those. */
  noMessageTags?: boolean;
  /** The tag being changed; absent, one is added. */
  value?: string | null;
  /** The other tags the thing has. */
  others?: string[];
  /** Put the tag on the thing. The menu waits for a promise, and says why when it fails. */
  onPick: (name: string) => unknown;
  /** Runs before a rename: what this place has not saved yet. */
  beforeRename?: () => Promise<unknown>;
  /** The tag has another name now, everywhere it was saved. */
  onRenamed?: (was: string, name: string) => void;
}

/** What is typed somewhere else (in a document), which keeps the focus and gives its keys to the menu. */
export interface TypedTag {
  text: string;
  /** Set by the menu: whether it took the key. */
  keys: MutableRefObject<((e: KeyboardEvent) => boolean) | null>;
}

const NOT_READ: QuickTagList = { rows: [], first: null, more: 0 };

/** The arrows stop at a place for a new tag too; no tag's name starts with a +. */
const placeKey = (parent: string) => `+${parent}`;
const isPlace = (key: string) => key.startsWith('+');

const NameRule = () => <Trans>Use letters, numbers, - and _.</Trans>;

/** A place for a new tag: its name is written right there, and Enter makes it. */
function NewTag({
  id,
  label,
  parent,
  others,
  making,
  onFocus,
  onMake,
}: {
  id: string;
  label: string;
  parent: string;
  others: string[];
  /** The tag that is being put on the thing. */
  making?: string;
  onFocus: () => void;
  onMake: (name: string) => void;
}) {
  const { t } = useLingui();
  const [text, setText] = useState('');
  const typed = toTag(text);
  const name = typed && (parent ? `${parent}.${typed}` : typed);
  const isOn = !!name && others.includes(name);
  return (
    <>
      <label
        title={name || label}
        className="flex cursor-text items-center gap-2 rounded px-1 py-0.5 text-muted-foreground focus-within:bg-accent focus-within:text-foreground hover:text-foreground pointer-coarse:py-2 [&:not(:focus-within)]:hover:bg-muted"
      >
        {name && name === making ? (
          <Loader2 className="size-3 shrink-0 animate-spin" />
        ) : (
          <Plus className="size-3 shrink-0" />
        )}
        <input
          id={id}
          value={text}
          aria-label={label}
          placeholder={label}
          data-testid={`quick-tag-add-${parent}`}
          className="min-w-0 flex-1 text-ellipsis border-none bg-transparent outline-none placeholder:text-muted-foreground"
          onFocus={onFocus}
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            if (e.key !== 'Enter' || e.nativeEvent.isComposing) return;
            e.preventDefault();
            if (name && !isOn) onMake(name);
          }}
        />
        {isOn ? (
          <Check className="size-3.5 shrink-0" aria-label={t`Already added`} />
        ) : (
          name && <CornerDownLeft className="size-3 shrink-0" />
        )}
      </label>
      {!typed && text.trim() && (
        <p className="px-1 text-xs text-muted-foreground">
          <NameRule />
        </p>
      )}
    </>
  );
}

/**
 * Change one tag: pick another, make a new one, or edit the tag itself. It knows nothing about the thing the tag is
 * on; `onPick` puts it there.
 */
export function QuickTag({
  project,
  root,
  everywhere,
  usable,
  noMessageTags,
  value,
  others = [],
  onPick,
  beforeRename,
  onRenamed,
  onClose,
  focus,
  startWith = '',
  typed,
}: QuickTagProps & {
  onClose?: () => void;
  focus?: boolean;
  /** What the field has in it at first, selected: the next key replaces it. */
  startWith?: string;
  /** Instead of the field. */
  typed?: TypedTag;
}) {
  const { t } = useLingui();
  const { tags: read, error } = useTags(project, everywhere);
  const tags = usable === null ? undefined : read;
  const [written, setText] = useState(startWith);
  const text = typed?.text ?? written;
  /** The row the arrows are on, for this text. Without it Enter takes the first match, and nothing when nothing is typed. */
  const [arrow, setArrow] = useState({ on: '', text });
  const active = arrow.text === text ? arrow.on : '';
  const setActive = (on: string) => setArrow({ on, text });
  const [form, setForm] = useState<'closed' | 'open' | 'left'>('closed');
  const list = useRef<HTMLUListElement>(null);
  const field = useRef<HTMLInputElement>(null);
  const id = useId();

  const byName = useMemo(() => new Map(tags?.map((tag) => [tag.name, tag])), [tags]);
  // Nothing to pick or edit before they are read: a tag would look undefined, and its form would save as empty.
  const { rows, first, more } = tags
    ? quickTagRows({
        tags: noMessageTags ? tags.filter((tag) => !tag.stream_inbox) : tags,
        root,
        value,
        others,
        text,
        usable: (name) => !usable || usable.has(name) || !byName.has(name),
        pickOnly: everywhere,
      })
    : NOT_READ;
  const canPick = rows.flatMap((row) => {
    if (row.kind === 'add') return [placeKey(row.parent)];
    return (row.kind === 'tag' || row.kind === 'new') && !others.includes(row.name) ? [row.name] : [];
  });
  // Enter in a document is a new line: there it takes a tag that exists, never the first place for a new one.
  const isNew = rows.some((row) => row.kind === 'new' && row.name === first);
  const target = canPick.includes(active) ? active : typed && isNew ? null : first;
  const lit = target ?? (text ? null : value);

  const pick = useMutation({
    mutationFn: async (name: string) => {
      if (name === value) return;
      // A name with no row was written at its place.
      const row = rows.find((row) => row.kind !== 'line' && row.kind !== 'add' && row.name === name);
      const isNew = row ? row.kind === 'new' : !byName.has(name);
      // Where only a known tag means one, a level nobody made is made too.
      if (isNew || (usable && !usable.has(name))) await Tag.define(name, undefined, project);
      await onPick(name);
    },
    onSuccess: () => {
      setText('');
      onClose?.();
    },
  });
  const choose = (name: string) => !pick.isPending && pick.mutate(name);
  /** The arrows are on `key`: a place is written in at once, any other row is taken from the field. */
  const goTo = (key: string) => {
    setActive(key);
    (isPlace(key) ? document.getElementById(`${id}-${key}`) : field.current)?.focus();
  };
  /** Whether `key` was an arrow that went to another row. */
  const moved = (key: string) => {
    const step = key === 'ArrowDown' ? 1 : key === 'ArrowUp' ? -1 : 0;
    if (!step || !canPick.length) return false;
    const at = canPick.indexOf(lit ?? '');
    goTo(canPick[at < 0 && step < 0 ? canPick.length - 1 : (at + step + canPick.length) % canPick.length]);
    return true;
  };
  useImperativeHandle(typed?.keys, () => ({ key }: KeyboardEvent) => {
    if (key !== 'Enter' || !target) return moved(key);
    choose(target);
    return true;
  });
  // Enter pressed before the tags were read is taken once they are.
  const early = useRef(false);
  useEffect(() => {
    if (!early.current || !tags) return;
    early.current = false;
    if (target) choose(target);
  });

  useEffect(() => {
    if (startWith) field.current?.select();
  }, [startWith]);
  useEffect(() => {
    if (lit) list.current?.querySelector('[data-lit]')?.scrollIntoView?.({ block: 'nearest' });
  }, [lit, tags]);

  const tag = value ? byName.get(value) : undefined;
  const editable = !!value && isTagEditable(tag ?? { name: value, system: false, status: null });
  if (form === 'open' && value) {
    return (
      <div className="text-[14px]">
        <TagEditForm
          tag={{
            name: value,
            entityId: tag?.id,
            title: tag?.title ?? '',
            description: tag?.description ?? '',
            color: tag?.color ?? null,
            iconKey: tag?.icon_key ?? null,
            status: tag?.status ?? null,
          }}
          project={project}
          rename={{ before: beforeRename }}
          onSaved={(name) => {
            if (name !== value) onRenamed?.(value, name);
            setForm('left');
            onClose?.();
          }}
          onCancel={() => setForm('left')}
        />
      </div>
    );
  }

  const Icon = iconForType('tag');
  return (
    <div
      data-testid="quick-tag"
      className="flex min-h-0 flex-col"
      onKeyDown={(e) => {
        if (!e.nativeEvent.isComposing && moved(e.key)) e.preventDefault();
      }}
    >
      {!typed && (
        <input
          ref={field}
          role="combobox"
          aria-expanded
          aria-controls={id}
          aria-activedescendant={target ? `${id}-${target}` : undefined}
          aria-label={everywhere ? t`Filter by tag` : t`Find or create a tag`}
          autoFocus={focus || form === 'left'}
          value={text}
          placeholder={everywhere ? t`Filter by tag` : t`Find or create a tag…`}
          data-testid="quick-tag-field"
          className="mb-2 h-6 w-full shrink-0 rounded border-none bg-transparent px-1 text-xs outline-none placeholder:text-muted-foreground"
          onChange={(e) => {
            setText(e.target.value);
            pick.reset();
          }}
          onKeyDown={(e) => {
            if (e.key !== 'Enter' || e.nativeEvent.isComposing) return;
            e.preventDefault();
            if (!tags) early.current = true;
            else if (target) (isPlace(target) ? goTo : choose)(target);
          }}
        />
      )}
      <TagError
        className="mb-2"
        error={pick.error ?? error}
        fallback={pick.error ? t`Could not set the tag` : t`Could not read the tags`}
      />
      <ul
        id={id}
        role="listbox"
        ref={list}
        className="max-h-72 min-h-0 overflow-auto"
        data-testid="quick-tag-rows"
      >
        {rows.map((row, at) => {
          if (row.kind === 'line') return <li key="line" role="separator" className="my-1 border-t border-border" />;
          if (row.kind === 'add') {
            const { name, parent, depth } = row;
            const leaf = name.split('.').at(-1)!;
            const key = placeKey(parent);
            return (
              <li key={key} role="none" className="text-sm" style={{ marginInlineStart: 4 + depth * 16 }}>
                <NewTag
                  id={`${id}-${key}`}
                  label={parent === name ? t`New tag under ${leaf}` : t`New tag beside ${leaf}`}
                  parent={parent}
                  others={others}
                  making={pick.isPending ? pick.variables : undefined}
                  onFocus={() => setActive(key)}
                  onMake={choose}
                />
              </li>
            );
          }
          const { kind, name, depth } = row;
          const known = byName.get(name);
          const isOn = others.includes(name);
          const isLit = kind !== 'path' && name === lit;
          const can = kind !== 'path' && !isOn;
          return (
            <li
              key={`${at}:${name}`}
              role="none"
              style={{ marginInlineStart: 4 + depth * 16 }}
              data-lit={isLit || undefined}
              className={cn(
                'flex items-center gap-2 rounded px-1 py-0.5 text-sm pointer-coarse:py-2',
                isLit ? 'bg-accent' : can && 'hover:bg-muted',
              )}
            >
              <div
                id={kind === 'path' ? undefined : `${id}-${name}`}
                role={kind === 'path' ? 'presentation' : 'option'}
                aria-selected={kind === 'path' ? undefined : name === value}
                aria-disabled={isOn || undefined}
                aria-label={kind === 'new' ? t`Create ${name}` : kind === 'tag' ? name : undefined}
                title={name}
                data-testid={`quick-tag-${kind}-${name}`}
                onClick={() => can && choose(name)}
                className={cn('flex min-w-0 flex-1 items-center gap-2', can ? 'cursor-pointer' : 'cursor-default')}
              >
                {pick.isPending && pick.variables === name ? (
                  <Loader2 className="size-3 shrink-0 animate-spin" />
                ) : kind === 'new' ? (
                  <Plus className="size-3 shrink-0" />
                ) : (
                  <Icon className="size-3 shrink-0" color={known?.color ?? undefined} />
                )}
                <span
                  className={cn(
                    'min-w-0 truncate',
                    kind === 'path' && 'text-muted-foreground',
                    kind !== 'new' && !known && 'italic text-muted-foreground',
                  )}
                >
                  {name.split('.').at(-1)}
                </span>
              </div>
              {kind === 'tag' && <TagStatusBadge status={known?.status} />}
              {kind === 'tag' && name === value && editable && (
                <button
                  type="button"
                  aria-label={t`Edit tag`}
                  title={t`Edit tag`}
                  data-testid="quick-tag-edit"
                  onClick={() => setForm('open')}
                  className="flex shrink-0 items-center gap-1 rounded p-0.5 text-xs text-muted-foreground hover:text-foreground"
                >
                  <Pencil className="size-3" />
                  <Trans>Edit</Trans>
                </button>
              )}
              {isOn && kind === 'tag' && <Check className="size-3.5 shrink-0" aria-label={t`Already added`} />}
              {name === target && kind !== 'path' && (
                <CornerDownLeft className="size-3 shrink-0 text-muted-foreground" />
              )}
            </li>
          );
        })}
      </ul>
      {!tags && !error && (
        <Loader2 aria-label={t`Loading…`} className="mx-1 size-3.5 animate-spin text-muted-foreground" />
      )}
      {more > 0 && (
        <p className="mt-1 px-2 text-xs text-muted-foreground">
          <Plural value={more} one="# more. Keep typing to find it." other="# more. Keep typing to find them." />
        </p>
      )}
      {!rows.length && tags && (
        <p className="px-1 text-xs text-muted-foreground">
          {toTag(text) ? (
            <Trans>No matching tags</Trans>
          ) : text.trim() ? (
            <NameRule />
          ) : everywhere ? (
            <Trans>No tags yet</Trans>
          ) : (
            <Trans>No tags yet. Type a name to make one.</Trans>
          )}
        </p>
      )}
    </div>
  );
}

const MENU = {
  align: 'start',
  collisionPadding: 8,
  className: cn(POPOVER_ROOM, 'w-72 p-3'),
  'data-testid': 'quick-tag-menu',
  // Escape in the edit form goes back to the tags.
  onEscapeKeyDown: (e: Event) => document.activeElement?.closest('.tag-card') && e.preventDefault(),
} as const;

/** The quick edit behind a button. */
export function QuickTagMenu({ trigger, ...quick }: QuickTagProps & { trigger: ReactElement }) {
  const [open, setOpen] = useState(false);
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>{trigger}</PopoverTrigger>
      <PopoverContent {...MENU}>
        <QuickTag {...quick} focus onClose={() => setOpen(false)} />
      </PopoverContent>
    </Popover>
  );
}

const stay = (e: Pick<Event, 'preventDefault'>) => e.preventDefault();
/** The menu never takes the focus from where its text is typed. */
const NO_FOCUS = { onOpenAutoFocus: stay, onCloseAutoFocus: stay, onFocusOutside: stay, onMouseDown: stay };

/** The quick edit at a place that is not React's, open for as long as it is rendered. */
export function QuickTagAt({
  anchor,
  ...quick
}: ComponentProps<typeof QuickTag> & { onClose: () => void; anchor: PopoverPlace }) {
  return (
    <PopoverAt anchor={anchor} onClose={quick.onClose} {...MENU} {...(quick.typed && NO_FOCUS)}>
      <QuickTag {...quick} focus />
    </PopoverAt>
  );
}
