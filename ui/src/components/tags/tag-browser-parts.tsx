import { useEffect, useLayoutEffect, useRef, useState, type PointerEvent, type ReactNode, type RefObject } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { ArrowLeft, ArrowRight, ChevronLeft, ChevronRight, Map as MapIcon, Search, X } from 'lucide-react';
import { Command } from 'cmdk';
import type { TypeId } from '@sdk';
import { splitNamespace, tagAncestors } from '@sdk/tags/grammar';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { LW_BASES } from '@src/components/milkdown-editor/plugins/fence-render/renderers/lw-schema';
import { basisWords } from '@src/components/ui/basis-badge';
import { WikiTip, openWikiModal } from '@src/components/wiki-tip';
import { BLOCK_TAG_PARAM } from '@src/navigation/asset-doc-types';
import { DockPointer } from '@src/navigation/DockPointer';
import { dockPointerForTypeId } from '@src/navigation/entity-pointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { useHistoryNav } from '@src/navigation/use-history-nav';
import { humanizeType } from '@src/utils/humanize';
import { paletteIndex, tagColors } from './tag-browser-colors';
import { leaf, searchKey, type pageOf, type StatementCounts } from './tag-browser-model';

/* Shared controls for Tags, Statements and Map. */

export const number = (n: number) => n.toLocaleString();
export const color = (i: number, n: number) => `var(--tb-${tagColors[paletteIndex(i, n)]})`;
export type OpenTag = (name: string, query?: string) => void;

export function TagBrowserLogo() {
  return (
    <svg viewBox="0 0 36 36" fill="none" aria-hidden="true" strokeWidth="4" strokeLinecap="round">
      {[6, 18, 30].map((y, i) => (
        <g key={y} style={{ color: ['var(--tb-iris)', 'var(--tb-sky)', 'var(--tb-jade)'][i] }}>
          <path d={`M4 18C17 18 16 ${y} 29 ${y}`} stroke="currentColor" />
          <circle cx="29" cy={y} r="3.5" fill="currentColor" />
        </g>
      ))}
      <circle cx="5" cy="18" r="4" fill="currentColor" />
    </svg>
  );
}

type SearchEntry = { name: string; search: string };

/** Keep the best 50 by match offset and name length, even for a term that matches the whole map. */
function searchResults(entries: SearchEntry[], text: string, term: string) {
  const exact = text.trim().toLowerCase();
  const results: { entry: SearchEntry; offset: number }[] = [];
  for (const entry of entries) {
    const match = entry.search.indexOf(term);
    if (match < 0) continue;
    const offset = entry.name === exact ? -1 : match;
    let i = results.length;
    while (i > 0) {
      const prev = results[i - 1];
      if (prev.offset < offset || (prev.offset === offset && prev.entry.name.length <= entry.name.length)) break;
      i--;
    }
    if (i === 50) continue;
    results.splice(i, 0, { entry, offset });
    if (results.length > 50) results.pop();
  }
  return results;
}

function SearchReset({ text, clear }: { text: string; clear: () => void }) {
  const { t } = useLingui();
  return text ? (
    <button aria-label={t`Clear search`} onClick={clear}>
      <X />
    </button>
  ) : (
    <kbd>/</kbd>
  );
}

export function StreamInboxSearch({ query, onChange }: { query: string; onChange: (query: string) => void }) {
  const { t } = useLingui();
  return (
    <div className="tb-search">
      <Search />
      <input
        aria-label={t`Search tags`}
        placeholder={t`Search tags`}
        value={query}
        onChange={(event) => onChange(event.target.value)}
        onKeyDown={(event) => {
          if (event.key === 'Escape') onChange('');
        }}
      />
      <SearchReset text={query} clear={() => onChange('')} />
    </div>
  );
}

export function BrowserSearch({
  entries,
  icon,
  query,
  open,
  clear,
  words,
}: {
  entries: SearchEntry[];
  /** The type whose icon a result has. */
  icon: string;
  query: string;
  open: OpenTag;
  clear: () => void;
  words: { placeholder: string; label: string; none: string };
}) {
  const [text, setText] = useState(query);
  const [focused, setFocused] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const term = searchKey(text);
  const matches = focused && term ? searchResults(entries, text, term) : [];
  const Icon = iconForType(icon);
  return (
    <Command className="tb-search" shouldFilter={false} loop onBlur={() => setFocused(false)}>
      <Search />
      <Command.Input
        ref={input}
        value={text}
        onValueChange={setText}
        placeholder={words.placeholder}
        aria-label={words.label}
        onFocus={() => setFocused(true)}
        onKeyDown={(e) => {
          if (e.key === 'Escape') {
            setText(query);
            input.current?.blur();
          }
          if (e.key === 'Enter' && !term && query) clear();
        }}
      />
      <SearchReset
        text={text}
        clear={() => {
          setText('');
          if (query) clear();
        }}
      />
      {focused && term && (
        <Command.List className="tb-results" onMouseDown={(e) => e.preventDefault()}>
          {!matches.length && <p>{words.none}</p>}
          {matches.map(({ entry }) => (
            <Command.Item
              key={entry.name}
              value={entry.name}
              onSelect={() => {
                input.current?.blur();
                open(entry.name, text.trim());
              }}
            >
              <Icon />
              <bdi>{entry.name}</bdi>
            </Command.Item>
          ))}
        </Command.List>
      )}
    </Command>
  );
}

export function Namespace({ name }: { name: string }) {
  const { t } = useLingui();
  const [ns] = splitNamespace(name);
  const label = ns || 'flow';
  return (
    <WikiTip
      wikiword="Ontology"
      fragment="namespaces"
      side="bottom"
      label={ns ? t`Tags in this namespace start with --${ns}--.` : t`Flowpad’s default namespace needs no prefix.`}
    >
      <button
        className="tb-namespace"
        aria-label={t`Namespace ${label}`}
        onClick={() => openWikiModal('Ontology', undefined, 'namespaces')}
      >
        {label}
      </button>
    </WikiTip>
  );
}

/** The same canonical name in all three modes. Only Tags and Map share search, filters and sorting. */
export function BrowserSwitch({
  at,
  name,
  noBlocks,
}: {
  at: 'tags' | 'blocks' | 'map';
  name: string;
  noBlocks?: string;
}) {
  const {
    go,
    options: { type, sort, q },
  } = useBrowserDock('forTagBrowser');
  const shared = at === 'blocks' ? { type: 'statement_doc', sort: '', q: '' } : { type, sort, q };
  const BlockIcon = iconForType('statement_doc');
  return (
    <ModeSwitch at={at} onChange={(map) => go(name, map ? { ...shared, view: 'map' } : shared)}>
      <button
        role="tab"
        data-testid="tb-switch-blocks"
        aria-selected={at === 'blocks'}
        disabled={!!noBlocks}
        title={noBlocks}
        onClick={() => at !== 'blocks' && go(name, {}, 'forBlockBrowser')}
      >
        <BlockIcon />
        <Trans>Statements</Trans>
      </button>
    </ModeSwitch>
  );
}

export function ModeSwitch({
  at,
  onChange,
  disabled,
  children,
}: {
  at: 'tags' | 'blocks' | 'map';
  onChange: (map: boolean) => void;
  disabled?: boolean;
  children?: ReactNode;
}) {
  const { t } = useLingui();
  const TagIcon = iconForType('tag');
  return (
    <div className="tb-switch" role="tablist" aria-label={t`Look at`}>
      <button
        role="tab"
        data-testid="tb-switch-tags"
        aria-selected={at === 'tags'}
        onClick={() => at !== 'tags' && onChange(false)}
      >
        <TagIcon />
        <Trans>Tags</Trans>
      </button>
      {children}
      <button
        role="tab"
        data-testid="tb-switch-map"
        aria-selected={at === 'map'}
        disabled={disabled}
        title={disabled ? t`Save or cancel your changes first.` : undefined}
        onClick={() => at !== 'map' && onChange(true)}
      >
        <MapIcon />
        <Trans>Map</Trans>
      </button>
    </div>
  );
}

type Paging = Pick<ReturnType<typeof pageOf>, 'page' | 'last' | 'start' | 'total'>;
export function Column({
  title,
  className,
  paging,
  move,
  children,
}: {
  title: string;
  className: string;
  paging: Paging;
  move: (page: number) => void;
  children: ReactNode;
}) {
  const { t } = useLingui();
  const { page, last, start, total } = paging;
  // Two quick clicks go two pages: the second counts from the page asked for, which is not drawn yet.
  const asked = useRef(page);
  useEffect(() => {
    asked.current = page;
  }, [page, total]);
  const step = (by: number) => {
    asked.current = Math.min(last, Math.max(1, asked.current + by));
    move(asked.current);
  };
  return (
    <section className={className} aria-label={title}>
      <div className="tb-heading">
        <h3>{title}</h3>
        {last === 1 ? (
          number(total)
        ) : (
          <>
            <span>
              {number(start + 1)} / {number(total)}
            </span>
            <button disabled={page === 1} aria-label={t`Previous ${title}`} onClick={() => step(-1)}>
              <ChevronLeft />
            </button>
            <button disabled={page === last} aria-label={t`Next ${title}`} onClick={() => step(1)}>
              <ChevronRight />
            </button>
          </>
        )}
      </div>
      <div className="tb-list">{children}</div>
    </section>
  );
}

/** "13 statements · stated", or each state with its count when they are mixed. */
export function useStatementLine() {
  const { t } = useLingui();
  const words = basisWords();
  return (counts: StatementCounts) => {
    const total = Object.values(counts).reduce((sum, n) => sum + n, 0);
    const line = total === 1 ? t`1 statement` : t`${number(total)} statements`;
    const states = LW_BASES.filter((basis) => counts[basis]);
    if (!states.length) return line;
    const one = states.length === 1 && !counts.unmarked;
    return `${line} · ${states.map((basis) => (one ? words[basis] : `${number(counts[basis])} ${words[basis]}`)).join(', ')}`;
  };
}

/** What a screen keeps in its address, and how it changes it: `open({node: 'a'})`; null takes one out. */
export function useDockOptions() {
  const { navigation, currentDock } = useDockNavigation();
  const options: Record<string, string> = currentDock?.options ?? {};
  const open = (patch: Record<string, string | null>) => {
    if (!currentDock) return;
    navigation.openDock(Object.entries(patch).reduce((dock, [key, value]) => dock.withOption(key, value), currentDock));
  };
  return { navigation, currentDock, options, open };
}

export const LoadingTags = () => (
  <div className="m-auto" role="status">
    <Trans>Loading tags…</Trans>
  </div>
);

export const TagsFailed = ({ onRetry }: { onRetry: () => void }) => (
  <div className="m-auto" role="status">
    <button onClick={onRetry}>
      <Trans>Couldn’t load tags. Try again</Trans>
    </button>
  </div>
);

export const TagsOnDesktop = () => (
  <p className="m-auto">
    <Trans>Tags are available on your desktop.</Trans>
  </p>
);

/** Where a browser is and how it moves: its address (`dock` makes it) says all of it but the row under the pointer. */
export function useBrowserDock(dock: 'forTagBrowser' | 'forBlockBrowser') {
  const { navigation, currentDock } = useDockNavigation();
  const [hover, setHover] = useState('');
  useEffect(() => setHover(''), [currentDock]);
  const name = DockPointer.parseTagPointer(currentDock?.pointer)?.tag ?? '';
  const options: Record<string, string> = currentDock?.options ?? {};
  const go = (target: string, next: Record<string, string>, destination = dock) => {
    const params = Object.fromEntries(Object.entries(next).filter(([, value]) => value));
    // Whose blocks these are stays the same wherever it goes.
    navigation.openDock(
      DockPointer[destination](target, params, currentDock?.layout).withOption('project', options.project),
    );
  };
  /** The way a column (`key`) turns its page; `more` are the options that change with it. */
  const move = (key: 'page' | 'right', more: Record<string, string>) => (page: number) =>
    go(name, { ...options, ...more, [key]: page > 1 ? String(page) : '' });
  return { navigation, name, options, hover, setHover, go, move };
}

/**
 * Open an entity, at its first block under `tag` when one is given; `ownTab`: outside the chat this is shown beside.
 * `false`: it is gone since it was listed.
 */
export async function openAt(
  navigation: ReturnType<typeof useDockNavigation>['navigation'],
  typeId: TypeId,
  tag: string | null,
  ownTab = false,
): Promise<boolean> {
  const dock = await dockPointerForTypeId(typeId).catch(() => null);
  if (dock) navigation.openDock(dock.withOption(BLOCK_TAG_PARAM, tag), undefined, { topLevel: ownTab });
  return !!dock;
}

/** Preview the row under the pointer, but keep the one shown while the pointer travels diagonally toward its children. */
export function useSteadyHover(shown: string | undefined, hover?: (name: string) => void) {
  const aim = useRef<{ x: number; y: number } | null>(null);
  return (name: string) => ({
    onFocus: () => hover?.(name),
    onPointerMove: (e: PointerEvent) => {
      if (!hover || e.pointerType !== 'mouse') return;
      const { clientX: x, clientY: y } = e;
      const start = aim.current;
      if (start && shown !== name && e.movementX) {
        const box = e.currentTarget.closest('.tb-map')?.querySelector('.tb-secondary')?.getBoundingClientRect();
        if (box) {
          const edge = box.left > x ? box.left : box.right;
          const projected = start.y + ((y - start.y) * (edge - start.x)) / (x - start.x);
          if ((edge - x) * e.movementX > 0 && projected >= box.top && projected <= box.bottom) return;
        }
      }
      aim.current = { x, y };
      if (shown !== name) hover(name);
    },
  });
}

/** How many rows fit the map. `titled`: narrow, the title sits above the rows and takes some of the height. */
export function useMapSize(map: RefObject<HTMLDivElement>, titled: boolean, drawn: unknown) {
  const [size, setSize] = useState({ narrow: false, rows: 7, items: 6 });
  useLayoutEffect(() => {
    if (!map.current) return;
    const observer = new ResizeObserver(([entry]) => {
      const { height } = entry.contentRect;
      const narrow = entry.target.clientWidth <= 650;
      const space = height - (narrow && titled ? 222 : 58);
      setSize({
        narrow,
        rows: Math.max(3, Math.min(13, Math.floor(space / 54))),
        items: Math.max(2, Math.min(11, Math.floor(space / 64))),
      });
    });
    observer.observe(map.current);
    return () => observer.disconnect();
  }, [map, titled, drawn]);
  return size;
}

/** `/` searches, the arrows walk the rows, Escape goes back. */
export function useBrowserKeys(map: RefObject<HTMLDivElement>, back: () => void) {
  useEffect(() => {
    if (!map.current) return;
    document.addEventListener('keydown', keys);
    return () => document.removeEventListener('keydown', keys);
  });

  function keys(event: KeyboardEvent) {
    const el = event.target as HTMLElement;
    const container = map.current?.parentElement;
    if (
      !container ||
      (el !== document.body && !container.contains(el)) ||
      el.closest('input, select') ||
      event.defaultPrevented ||
      event.altKey ||
      event.ctrlKey ||
      event.metaKey
    )
      return;
    if (event.key === '/') {
      event.preventDefault();
      container.querySelector('input')?.focus();
    } else if (event.key === 'Escape') back();
    else if (event.key.startsWith('Arrow')) {
      event.preventDefault();
      const first = map.current?.querySelector('.tb-primary .tb-row, .tb-secondary .tb-row');
      const section = el.closest('section') ?? first?.closest('section');
      const buttons = Array.from(section?.querySelectorAll<HTMLButtonElement>('.tb-list button:enabled') ?? []);
      if (event.key === 'ArrowRight' || event.key === 'ArrowLeft') {
        map.current
          ?.querySelector<HTMLButtonElement>(
            event.key === 'ArrowRight' ? '.tb-secondary .tb-row' : '.tb-primary .tb-row',
          )
          ?.focus();
      } else {
        const i = buttons.findIndex((b) => b === el);
        const next = event.key === 'ArrowDown' ? i + 1 : i <= 0 ? buttons.length - 1 : i - 1;
        buttons[next % buttons.length]?.focus();
      }
    }
  }
}

/** Back, forward and the way down to `name`; what the bar has besides comes at its end. */
export function PathBar({
  name,
  all,
  label,
  back,
  open,
  children,
}: {
  name: string;
  /** The word for everything, where `name` is one step of it. */
  all: string;
  label: string;
  back: () => void;
  open: OpenTag;
  children?: ReactNode;
}) {
  const { t } = useLingui();
  const history = useHistoryNav();
  const current = useRef<HTMLButtonElement>(null);
  useLayoutEffect(() => {
    current.current?.scrollIntoView({ inline: 'nearest', block: 'nearest' });
  }, [name]);
  return (
    <div className="tb-bar">
      <nav aria-label={label}>
        <button aria-label={t`Back`} disabled={!history.canGoBack && !name} onClick={back}>
          <ArrowLeft />
        </button>
        <button aria-label={t`Forward`} disabled={!history.canGoForward} onClick={history.goForward}>
          <ArrowRight />
        </button>
        <button onClick={() => open('')}>{name ? all : t`Overview`}</button>
        {name && (
          <div className="tb-trail">
            {tagAncestors(name, true).map((path) => (
              <span key={path}>
                <ChevronRight />
                <button
                  ref={path === name ? current : undefined}
                  aria-current={path === name ? 'page' : undefined}
                  title={path}
                  onClick={() => open(path)}
                >
                  {humanizeType(leaf(path))}
                </button>
              </span>
            ))}
          </div>
        )}
      </nav>
      {children}
    </div>
  );
}

export function BrowserFooter({ children }: { children: ReactNode }) {
  return (
    <footer>
      <span>{children}</span>
      <span>
        <kbd>↑</kbd> <kbd>↓</kbd> <Trans>Browse</Trans>&ensp; <kbd>↵</kbd> <Trans>Open</Trans>&ensp; <kbd>Esc</kbd>{' '}
        <Trans>Back</Trans>
      </span>
    </footer>
  );
}
