import { useEffect, useId, useMemo, useRef, useState } from 'react';
import { Plural, Trans, useLingui } from '@lingui/react/macro';
import { useMutation } from '@tanstack/react-query';
import { Check, CornerDownLeft, Loader2, Pencil, Plus } from 'lucide-react';
import { RESERVED_TAG_ROOTS } from '@sdk';
import { useTags } from '@sdk/react/hooks';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { Popover, PopoverAnchor, PopoverContent } from '@src/components/ui/popover';
import { errorMessage } from '@src/lib/error-message';
import { cn } from '@src/lib/utils';
import { quickTagRows } from './quick-tag-rows';
import { TagEditForm } from './TagEditForm';
import { TagStatusBadge } from './TagStatusBadge';
import '../tag-browser.css';
import './quick-tag.css';

export interface QuickTagProps {
  /** The project the thing is in: whose tags these are. Absent: the person's own. */
  project?: string | null;
  /** The branch this place picks from; absent, all of them. */
  root?: string;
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

/**
 * Change one tag: pick another, make a new one, or edit the tag itself. It knows nothing about the thing the tag is
 * on; `onPick` puts it there.
 */
export function QuickTag({
  project,
  root,
  value,
  others = [],
  onPick,
  beforeRename,
  onRenamed,
  onClose,
  focus,
}: QuickTagProps & { onClose?: () => void; focus?: boolean }) {
  const { t } = useLingui();
  const { tags, error, define } = useTags(project);
  const [text, setText] = useState('');
  /** The row the arrows are on. Without it Enter takes the first match, and nothing when nothing is typed. */
  const [active, setActive] = useState<string | null>(null);
  const [form, setForm] = useState<'closed' | 'open' | 'left'>('closed');
  const list = useRef<HTMLUListElement>(null);
  const id = useId();

  const byName = useMemo(() => new Map(tags?.map((tag) => [tag.name, tag])), [tags]);
  const { rows, first, more } = quickTagRows({ tags: tags ?? [], root, value, others, text });
  const canPick = rows.flatMap((row) =>
    (row.kind === 'tag' || row.kind === 'new') && !others.includes(row.name) ? [row.name] : [],
  );
  const target = active && canPick.includes(active) ? active : first;
  const lit = target ?? (text ? null : value);

  const pick = useMutation({
    mutationFn: async (name: string) => {
      if (name === value) return;
      if (rows.some((row) => row.kind === 'new' && row.name === name)) await define(name);
      await onPick(name);
    },
    onSuccess: () => {
      setText('');
      onClose?.();
    },
  });
  const choose = (name: string) => !pick.isPending && pick.mutate(name);

  useEffect(() => {
    if (lit) list.current?.querySelector('[data-lit]')?.scrollIntoView?.({ block: 'nearest' });
  }, [lit, tags]);

  const tag = value ? byName.get(value) : undefined;
  const editable =
    !!value && !tag?.system && tag?.status !== 'agreed' && (!!tag?.id || !RESERVED_TAG_ROOTS.has(value.split('.')[0]));
  if (form === 'open' && value) {
    return (
      <div className="tag-browser tag-in-menu">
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
    <div data-testid="quick-tag">
      <input
        role="combobox"
        aria-expanded
        aria-controls={id}
        aria-activedescendant={target ? `${id}-${target}` : undefined}
        aria-label={t`Find or create a tag`}
        autoFocus={focus || form === 'left'}
        value={text}
        placeholder={t`Find or create a tag…`}
        data-testid="quick-tag-field"
        className="h-6 w-full rounded border-none bg-transparent px-1 text-xs outline-none placeholder:text-muted-foreground"
        onChange={(e) => {
          setText(e.target.value);
          setActive(null);
          pick.reset();
        }}
        onKeyDown={(e) => {
          if (e.nativeEvent.isComposing) return;
          if (e.key === 'Enter') {
            e.preventDefault();
            if (target) choose(target);
          } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
            e.preventDefault();
            const step = e.key === 'ArrowDown' ? 1 : -1;
            const at = canPick.indexOf(lit ?? '');
            setActive(canPick[at < 0 && step < 0 ? canPick.length - 1 : (at + step + canPick.length) % canPick.length]);
          }
        }}
      />
      {(pick.error ?? error) && (
        <p
          role="alert"
          className="mt-2 whitespace-pre-line rounded border border-destructive bg-destructive/10 px-2 py-1 text-xs"
        >
          {pick.error
            ? errorMessage(pick.error, t`Could not set the tag`)
            : errorMessage(error, t`Could not read the tags`)}
        </p>
      )}
      <ul id={id} role="listbox" ref={list} className="mt-2 max-h-72 overflow-auto" data-testid="quick-tag-rows">
        {rows.map((row, at) => {
          if (row.kind === 'line') return <li key="line" role="separator" className="my-1 border-t border-border" />;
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
                  className="rounded p-0.5 text-muted-foreground hover:text-foreground"
                >
                  <Pencil className="size-3" />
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
      {more > 0 && (
        <p className="mt-1 px-2 text-xs text-muted-foreground">
          <Plural value={more} one="# more. Keep typing to find it." other="# more. Keep typing to find them." />
        </p>
      )}
      {!rows.length && tags && (
        <p className="mt-2 px-1 text-xs text-muted-foreground">
          {text.trim() ? (
            <Trans>Use letters, numbers, - and _.</Trans>
          ) : (
            <Trans>No tags yet. Type a name to make one.</Trans>
          )}
        </p>
      )}
    </div>
  );
}

/** The quick edit as the content of an open popover. */
export function QuickTagContent(props: QuickTagProps & { onClose: () => void; anchor?: HTMLElement }) {
  const { anchor, ...quick } = props;
  return (
    <PopoverContent
      align="start"
      collisionPadding={8}
      className="w-72 p-3"
      data-testid="quick-tag-menu"
      // Escape in the edit form goes back to the tags.
      onEscapeKeyDown={(e) => document.activeElement?.closest('.tag-in-menu') && e.preventDefault()}
      // A press on what opened it is that thing's to handle: it closes the menu.
      onInteractOutside={(e) => anchor?.contains(e.target as Node) && e.preventDefault()}
    >
      <QuickTag {...quick} focus />
    </PopoverContent>
  );
}

/** The quick edit at an element that is not React's (a card in a document), open for as long as it is rendered. */
export function QuickTagAt({ anchor, ...props }: QuickTagProps & { onClose: () => void; anchor: HTMLElement }) {
  return (
    <Popover open onOpenChange={(open) => !open && props.onClose()}>
      <PopoverAnchor virtualRef={{ current: anchor }} />
      <QuickTagContent {...props} anchor={anchor} />
    </Popover>
  );
}
