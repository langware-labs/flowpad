import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { useQuery } from '@tanstack/react-query';
import { ArrowLeft, ArrowRight, ChevronLeft, ChevronRight, GitFork, RefreshCw, Search, X } from 'lucide-react';
import { Command } from 'cmdk';
import { ActionInfo, dataContext, dataManager, FlowMessage, TypeId } from '@sdk';
import { useEntityOps, type EntityOpListener } from '@sdk/react/hooks';
import { splitNamespace, tagAncestors } from '@sdk/tags/grammar';
import { useEntityBatchState } from '@src/components/entity-batch/EntityBatchHydrator';
import { iconForType, labelForType } from '@src/components/graph-view/icons/iconRegistry';
import { fetchSubgraph } from '@src/components/graph-view/graph/fetchSubgraph';
import type { GraphNodePayload } from '@src/components/graph-view/graph/loadDepGraph';
import type { LwBasis } from '@src/components/milkdown-editor/plugins/fence-render/renderers/lw-schema';
import { WikiTip, openWikiModal } from '@src/components/wiki-tip';
import { lastEditsSaved } from '@src/hooks/use-markdown-content';
import { BLOCK_TAG_PARAM } from '@src/navigation/asset-doc-types';
import { DockPointer } from '@src/navigation/DockPointer';
import { dockPointerForTypeId } from '@src/navigation/entity-pointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { useHistoryNav } from '@src/navigation/use-history-nav';
import { messageLabel } from './tag-chip';
import { TagBrowserMap } from './TagBrowserMap';
import {
  indexTags,
  itemCount,
  itemKey,
  leaf,
  outdates,
  subtagCount,
  pageOf,
  searchKey,
  shownType,
  statementsAt,
  tagList,
  type TagBranch,
  type TagIndex,
} from './tag-browser-model';
import './tag-browser.css';

const number = (n: number) => n.toLocaleString();
const colors = ['iris', 'blue', 'sky', 'jade', 'lime', 'amber', 'orange', 'rose', 'pink'];
const color = (i: number, n: number) =>
  `var(--tb-${colors[Math.round((i * (colors.length - 1)) / Math.max(n - 1, 1))]})`;
type OpenTag = (name: string, query?: string) => void;

function TagSearch({
  tags,
  query,
  open,
  clear,
}: {
  tags: TagBranch[];
  query: string;
  open: OpenTag;
  clear: () => void;
}) {
  const { t } = useLingui();
  const [text, setText] = useState(query);
  const [focused, setFocused] = useState(false);
  const input = useRef<HTMLInputElement>(null);
  const term = searchKey(text);
  const matches =
    focused && term
      ? tags
          .filter((tag) => tag.search.includes(term))
          .sort((a, b) => a.search.indexOf(term) - b.search.indexOf(term) || a.name.length - b.name.length)
      : [];
  const TagIcon = iconForType('tag');
  return (
    <Command className="tb-search" shouldFilter={false} loop onBlur={() => setFocused(false)}>
      <Search />
      <Command.Input
        ref={input}
        value={text}
        onValueChange={setText}
        placeholder={t`Search ${number(tags.length)} tags`}
        aria-label={t`Search tags`}
        onFocus={() => setFocused(true)}
        onKeyDown={(e) => {
          if (e.key === 'Escape') {
            setText(query);
            input.current?.blur();
          }
          if (e.key === 'Enter' && !term && query) clear();
        }}
      />
      {text ? (
        <button
          aria-label={t`Clear search`}
          onClick={() => {
            setText('');
            if (query) clear();
          }}
        >
          <X />
        </button>
      ) : (
        <kbd>/</kbd>
      )}
      {focused && term && (
        <Command.List className="tb-results" onMouseDown={(e) => e.preventDefault()}>
          {!matches.length && (
            <p>
              <Trans>No matching tags</Trans>
            </p>
          )}
          {matches.slice(0, 50).map((tag) => (
            <Command.Item
              key={tag.name}
              value={tag.name}
              onSelect={() => {
                input.current?.blur();
                open(tag.name, text.trim());
              }}
            >
              <TagIcon />
              <bdi>{tag.name}</bdi>
            </Command.Item>
          ))}
        </Command.List>
      )}
    </Command>
  );
}

function Namespace({ name }: { name: string }) {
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

type Paging = Pick<ReturnType<typeof pageOf>, 'page' | 'last' | 'start' | 'total'>;
function Column({
  title,
  primary,
  paging,
  move,
  children,
}: {
  title: string;
  primary: boolean;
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
    <section className={primary ? 'tb-primary' : 'tb-secondary'} aria-label={title}>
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

function ParentList({
  index,
  tag,
  peers,
  open,
}: {
  index: TagIndex;
  tag: TagBranch;
  peers: TagBranch[];
  open: OpenTag;
}) {
  const { t } = useLingui();
  const TagIcon = iconForType('tag');
  const names = peers.map((p) => index.tags.get(p.parent)?.label || t`All tags`);
  const list = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    list.current?.querySelector('[aria-current]')?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }, [tag]);
  return (
    <section className="tb-parents">
      <div className="tb-heading">
        <h3>{peers.length > 1 ? t`Parents` : t`Parent`}</h3>
      </div>
      <div className="tb-list" ref={list}>
        {peers.map((peer, i) => {
          const exact = peer === tag;
          const name = names[i];
          return (
            <button
              key={peer.name}
              aria-current={exact || undefined}
              title={exact ? t`Open ${name}` : t`Switch to ${peer.name}`}
              onClick={() => open(exact ? peer.parent : peer.name)}
            >
              <TagIcon />
              <bdi>{names.indexOf(name) !== names.lastIndexOf(name) ? peer.parent || name : name}</bdi>
            </button>
          );
        })}
      </div>
    </section>
  );
}

/** "13 statements · stated", or each state with its count when a doc mixes them. */
function useStatementLine() {
  const { t } = useLingui();
  const words: Record<LwBasis, string> = { stated: t`stated`, proven: t`proven`, proposed: t`proposed` };
  return ({ counts }: NonNullable<ReturnType<typeof statementsAt>>) => {
    const total = Object.values(counts).reduce((sum, n) => sum + n, 0);
    const line = total === 1 ? t`1 statement` : t`${number(total)} statements`;
    const states = (Object.keys(words) as LwBasis[]).filter((basis) => counts[basis]);
    if (!states.length) return line;
    const one = states.length === 1 && !counts.unmarked;
    return `${line} · ${states.map((basis) => (one ? words[basis] : `${number(counts[basis])} ${words[basis]}`)).join(', ')}`;
  };
}

function ItemRows({ items, tag }: { items: GraphNodePayload[]; tag: string }) {
  const { t } = useLingui();
  const statementLine = useStatementLine();
  const { navigation } = useDockNavigation();
  const [failed, setFailed] = useState('');
  const ids = items.filter((item) => item.type === FlowMessage.type).map((item) => item.id);
  const { data: messages, settled } = useEntityBatchState<FlowMessage>(FlowMessage.type, ids);

  async function open(item: GraphNodePayload) {
    try {
      if (item.type === 'file') {
        const path =
          item.properties?.path ||
          item.properties?.asset_ref ||
          (await dataManager.callAction<void, { abs_path?: string }>(new ActionInfo('', 'file', item.id)))?.abs_path;
        if (typeof path === 'string' && path) return navigation.openFile(path);
      } else {
        const dock = await dockPointerForTypeId(new TypeId(item.type, item.id));
        // A statements doc opens at the first of its blocks under this tag.
        const at = statementsAt(item, tag)?.inBlock ? tag : null;
        if (dock) return navigation.openDock(dock.withOption(BLOCK_TAG_PARAM, at));
      }
    } catch {
      // Missing rows can outlive the last successful snapshot.
    }
    setFailed(itemKey(item));
  }

  return items.map((item, i) => {
    const type = shownType(item);
    const Icon = iconForType(type);
    const statements = statementsAt(item, tag);
    const isMessage = item.type === FlowMessage.type;
    const message = isMessage ? messages.find((m) => m.id === item.id) : undefined;
    const [sender, subject] = messageLabel(message);
    const label = subject || statements?.heading || item.label || item.id;
    const date = message?.occurredAt;
    return (
      <button
        className="tb-row tb-item"
        style={{ color: color(i, items.length) }}
        key={itemKey(item)}
        disabled={isMessage && !settled}
        onClick={() => void open(item)}
      >
        <Icon />
        <span>
          <b dir="auto">{isMessage && !settled ? t`Loading message…` : label}</b>
          <small dir="auto">
            {failed === itemKey(item)
              ? t`Couldn’t open item. Refresh tags and try again.`
              : sender || (statements ? statementLine(statements) : labelForType(type))}
          </small>
        </span>
        {date && (
          <time dateTime={date}>
            {new Date(date).toLocaleDateString(undefined, { month: 'short', day: 'numeric' })}
          </time>
        )}
      </button>
    );
  });
}

function TagRows({
  rows,
  type,
  preview,
  open,
  hover,
}: {
  rows: TagBranch[];
  type: string;
  preview?: TagBranch;
  open: OpenTag;
  hover?: (name: string) => void;
}) {
  const TagIcon = iconForType('tag');
  // Keep the preview steady while the pointer travels diagonally toward its children.
  const aim = useRef<{ x: number; y: number } | null>(null);
  return rows.map((tag, i) => {
    const count = itemCount(tag, type);
    return (
      <button
        key={tag.name}
        data-tag-name={tag.name}
        title={tag.name}
        className={preview === tag ? 'tb-row tb-preview' : 'tb-row'}
        style={{ color: color(i, rows.length) }}
        onFocus={() => hover?.(tag.name)}
        onPointerMove={(e) => {
          if (!hover || e.pointerType !== 'mouse') return;
          const { clientX: x, clientY: y } = e;
          const start = aim.current;
          if (start && preview !== tag && e.movementX) {
            const box = e.currentTarget.closest('.tb-map')?.querySelector('.tb-secondary')?.getBoundingClientRect();
            if (box) {
              const edge = box.left > x ? box.left : box.right;
              const projected = start.y + ((y - start.y) * (edge - start.x)) / (x - start.x);
              if ((edge - x) * e.movementX > 0 && projected >= box.top && projected <= box.bottom) return;
            }
          }
          aim.current = { x, y };
          if (preview !== tag) hover(tag.name);
        }}
        onClick={() => open(tag.name)}
      >
        <TagIcon />
        <bdi>{tag.label}</bdi>
        <small>{count ? number(count) : '–'}</small>
        {tag.children.length > 0 && <ChevronRight />}
      </button>
    );
  });
}

const LoadingTags = () => (
  <div className="m-auto" role="status">
    <Trans>Loading tags…</Trans>
  </div>
);

/**
 * Reload the snapshot when a row changes what it says about tags: the doc just re-tagged and left is indexed after
 * this opens. One reload at a time, and one more for what changed meanwhile (indexing a folder is a burst).
 */
function useFollowTags(index: TagIndex | undefined, refetch: () => Promise<unknown>) {
  const latest = useRef({ index, refetch });
  latest.current = { index, refetch };
  const reload = useRef({ running: false, again: false });
  const types = useMemo(() => dataManager.getAllTypeInfos().map((info) => info.type_name), []);
  const onChange = useCallback<EntityOpListener>(({ type, id }, _op, row) => {
    if (!outdates(latest.current.index, { type, id }, row)) return;
    const state = reload.current;
    state.again = true;
    if (state.running) return;
    state.running = true;
    void (async () => {
      while (state.again) {
        state.again = false;
        await latest.current.refetch();
      }
      state.running = false;
    })();
  }, []);
  useEntityOps(types, onChange);
}

export function TagBrowserView() {
  const available = dataContext.caps.localFiles;
  const { data, refetch, isFetching } = useQuery({
    queryKey: ['tags', 'browser'],
    queryFn: async () => {
      await lastEditsSaved(); // the tag just changed in the doc this was opened from
      const snapshot = await fetchSubgraph('tag');
      if (!snapshot) throw new Error('Missing tag projection');
      return indexTags(snapshot);
    },
    enabled: available,
    staleTime: 0, // a tag changed while this was closed: it follows changes only while it is open
    retry: false,
    refetchOnWindowFocus: false,
  });
  useFollowTags(data, refetch);
  if (!available)
    return (
      <p className="m-auto">
        <Trans>Tags are available on your desktop.</Trans>
      </p>
    );
  if (!data && isFetching) return <LoadingTags />;
  if (!data)
    return (
      <div className="m-auto" role="status">
        <button onClick={() => void refetch()}>
          <Trans>Couldn’t load tags. Try again</Trans>
        </button>
      </div>
    );
  return <Browser index={data} refresh={() => void refetch()} busy={isFetching} />;
}

function Browser({ index, refresh, busy }: { index: TagIndex; refresh: () => void; busy: boolean }) {
  const { t } = useLingui();
  const { navigation, currentDock } = useDockNavigation();
  const history = useHistoryNav();
  const name = DockPointer.parseTagPointer(currentDock?.pointer)?.tag ?? '';
  const options = currentDock?.options ?? {};
  const { sort = 'items', q = '' } = options;
  const typeLabel = (key: string) =>
    key === FlowMessage.type ? t`Messages` : key === 'file' ? t`Files` : labelForType(key);
  const tag = index.tags.get(name);
  const type = options.type === 'tag' || tag?.counts.has(options.type) ? options.type : '';
  const tags = useMemo(
    () => [...index.tags.values()].filter((a) => a.name && (!type || type === 'tag' || a.counts.has(type))),
    [index, type],
  );
  const [hover, setHover] = useState('');
  useEffect(() => setHover(''), [currentDock]);
  const map = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ narrow: false, rows: 7, items: 6 });
  useLayoutEffect(() => {
    if (!map.current) return;
    const observer = new ResizeObserver(([entry]) => {
      const { height } = entry.contentRect;
      const narrow = entry.target.clientWidth <= 650;
      const space = height - (narrow && name ? 222 : 58);
      setSize({
        narrow,
        rows: Math.max(3, Math.min(13, Math.floor(space / 54))),
        items: Math.max(2, Math.min(11, Math.floor(space / 64))),
      });
    });
    observer.observe(map.current);
    return () => observer.disconnect();
  }, [name, tag]);

  const go = (target: string, next: Record<string, string>) => {
    const params = Object.fromEntries(Object.entries(next).filter(([, value]) => value));
    navigation.openDock(DockPointer.forTagBrowser(target, params, currentDock?.layout));
  };
  const open: OpenTag = (target, query = '') =>
    go(target, {
      type: type === 'tag' || index.tags.get(target)?.counts.has(type) ? type : '',
      sort: options.sort,
      q: query,
    });
  useEffect(() => {
    if (!tag) return;
    document.addEventListener('keydown', keys);
    return () => document.removeEventListener('keydown', keys);
  });

  if (!tag && busy) return <LoadingTags />;
  if (!tag)
    return (
      <div className="m-auto text-center">
        <p>
          <Trans>Tag {name} is unavailable.</Trans>
        </p>
        <button className="text-primary" onClick={() => open('')}>
          <Trans>All tags</Trans>
        </button>
      </div>
    );

  const overview = !name;
  const children = tagList(tag, type, sort);
  const hasItems = !!tag.items.size && type !== 'tag';
  const compact = !overview && hasItems && children.length > 0 && children.length <= 3;
  const both = !overview && hasItems && children.length > 0 && !compact;
  const showTags = !compact && !!children.length && !(both && size.narrow && options.show === 'items');
  const first = pageOf(children, options.page, size.rows);
  const preview =
    overview && !size.narrow
      ? (first.rows.find((a) => a.name === (hover || options.branch)) ?? first.rows[0])
      : undefined;
  const rightTag = preview ?? tag;
  const rightTags = preview && (!type || type === 'tag') ? tagList(preview, type, sort) : [];
  const rightPage = preview && preview.name !== options.branch ? undefined : options.right;
  const subtags = pageOf(rightTags, rightPage, size.rows);
  const showRight = overview ? !!preview : !showTags || (both && !size.narrow);
  const items = showRight && !rightTags.length && type !== 'tag' ? Array.from(rightTag.items) : [];
  const matching = type ? items.filter((item) => shownType(item) === type) : items;
  const linked = pageOf(matching, rightPage, size.items);
  const peers = index.peers.get(leaf(name)) ?? [];
  const hasParents = !!tag.parent || peers.length > 1;
  const descendants = subtagCount(tag, type);
  const crumbs = name ? tagAncestors(name, true) : [];
  const TagIcon = iconForType('tag');
  const back = () => (history.canGoBack ? history.goBack() : open(tag.parent));
  const moveRight = (page: number) =>
    go(name, { ...options, branch: preview?.name ?? '', right: page > 1 ? String(page) : '' });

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
      const section = el.closest('section') ?? map.current?.querySelector('.tb-primary');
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

  return (
    <div className="tag-browser" data-testid="tag-browser">
      <header>
        <div className="tb-brand">
          <svg viewBox="0 0 36 36" fill="none" aria-hidden="true" strokeWidth="4" strokeLinecap="round">
            {[6, 18, 30].map((y, i) => (
              <g key={y} style={{ color: ['var(--tb-iris)', 'var(--tb-sky)', 'var(--tb-jade)'][i] }}>
                <path d={`M4 18C17 18 16 ${y} 29 ${y}`} stroke="currentColor" />
                <circle cx="29" cy={y} r="3.5" fill="currentColor" />
              </g>
            ))}
            <circle cx="5" cy="18" r="4" fill="currentColor" />
          </svg>
          <h1>
            <Trans>Tag browser</Trans>
          </h1>
          <Namespace name={name} />
        </div>
        <div className="tb-filters" role="group" aria-label={t`Filter by link type`}>
          {['', ...index.types].map((key) => {
            const Icon = iconForType(key);
            const count = itemCount(tag, key);
            return (
              <button
                key={key}
                aria-pressed={type === key}
                disabled={!!key && !count && key !== type}
                onClick={() => go(name, { type: key, sort: options.sort, q })}
              >
                {key ? (
                  <>
                    <Icon />
                    {typeLabel(key)}
                    <small>{number(count)}</small>
                  </>
                ) : (
                  t`All`
                )}
              </button>
            );
          })}
        </div>
        <TagSearch
          key={name + '/' + q}
          tags={tags}
          query={q}
          open={open}
          clear={() => go(name, { ...options, q: '' })}
        />
        <button
          className="tb-icon"
          aria-label={t`Refresh tags`}
          title={t`Refresh tags`}
          disabled={busy}
          onClick={refresh}
        >
          <RefreshCw />
        </button>
        <button
          className="tb-icon tb-graph"
          data-testid="tag-browser-graph"
          aria-label={t`Open tag graph`}
          title={t`Open tag graph`}
          onClick={() => navigation.openDock(DockPointer.forTagGraph(name, { render: 'atlas' }))}
        >
          <GitFork />
        </button>
      </header>
      <div className="tb-bar">
        <nav aria-label={t`Tag path`}>
          <button aria-label={t`Back`} disabled={!history.canGoBack && overview} onClick={back}>
            <ArrowLeft />
          </button>
          <button aria-label={t`Forward`} disabled={!history.canGoForward} onClick={history.goForward}>
            <ArrowRight />
          </button>
          <button onClick={() => open('')}>{overview ? t`Overview` : t`All tags`}</button>
          {crumbs.map((path) => (
            <span key={path}>
              <ChevronRight />
              <button aria-current={path === name ? 'page' : undefined} title={path} onClick={() => open(path)}>
                {index.tags.get(path)?.label}
              </button>
            </span>
          ))}
        </nav>
        {both && size.narrow && (
          <button onClick={() => go(name, { ...options, show: showTags ? 'items' : '' })}>
            {showTags ? t`Items` : t`Subtags`}
          </button>
        )}
        {showTags && (
          <select
            aria-label={t`Sort tags`}
            value={type === 'tag' && sort === 'items' ? 'children' : sort}
            onChange={(e) => go(name, { type, q, sort: e.target.value === 'items' ? '' : e.target.value })}
          >
            {type !== 'tag' && (
              <option value="items">
                <Trans>Most items</Trans>
              </option>
            )}
            <option value="children">
              <Trans>Most subtags</Trans>
            </option>
            <option value="name">
              <Trans>A to Z</Trans>
            </option>
          </select>
        )}
      </div>
      <div
        ref={map}
        className="tb-map"
        data-overview={overview}
        data-parents={hasParents}
        data-both={showTags && showRight}
      >
        <TagBrowserMap>
          {hasParents && <ParentList tag={tag} index={index} peers={peers} open={open} />}
          <section className="tb-origin">
            <h2>{overview ? t`All tags` : tag.label}</h2>
            {name && <code dir="ltr">{name}</code>}
            <div className="tb-counts">
              {(!!descendants || !hasItems) && (
                <span>
                  {number(descendants)} {overview ? t`tags` : descendants === 1 ? t`subtag` : t`subtags`}
                </span>
              )}
              {type !== 'tag' && (
                <span>
                  {number(itemCount(tag, type))} {itemCount(tag, type) === 1 ? t`item` : t`items`}
                </span>
              )}
            </div>
            {tag.description && <p dir="auto">{tag.description}</p>}
            {name && !tag.items.size && tag.events > 0 && (
              <p>
                <Trans>{number(tag.events)} events observed</Trans>
              </p>
            )}
            {compact &&
              children.map((child) => (
                <button key={child.name} onClick={() => open(child.name)}>
                  <TagIcon />
                  {child.label}
                  <small>{number(itemCount(child, type))}</small>
                </button>
              ))}
            {(!size.narrow || overview) && (showTags || !!linked.total) && <div className="tb-hub" />}
          </section>
          {showTags && (
            <Column
              primary
              title={overview ? t`Top level` : t`Subtags`}
              paging={first}
              move={(page) => go(name, { ...options, page: page > 1 ? String(page) : '', branch: '', right: '' })}
            >
              <TagRows
                rows={first.rows}
                type={type}
                preview={preview}
                open={open}
                hover={preview ? setHover : undefined}
              />
            </Column>
          )}
          {showRight &&
            (rightTags.length ? (
              <Column primary={false} title={t`Subtags`} paging={subtags} move={moveRight}>
                <TagRows rows={subtags.rows} type={type} open={open} />
              </Column>
            ) : (
              <Column
                primary={!showTags}
                title={type === 'tag' ? t`Subtags` : t`Items`}
                paging={linked}
                move={moveRight}
              >
                {matching.length ? (
                  <ItemRows items={linked.rows} tag={rightTag.name} />
                ) : (
                  <p>{type === 'tag' ? t`No subtags. Select All to see linked items.` : t`No items tagged yet.`}</p>
                )}
              </Column>
            ))}
        </TagBrowserMap>
      </div>
      <footer>
        <span>{overview ? t`Select a tag to explore` : t`Select a tag or item to open it`}</span>
        <span>
          <kbd>↑</kbd> <kbd>↓</kbd> <Trans>Browse</Trans>&ensp; <kbd>↵</kbd> <Trans>Open</Trans>&ensp; <kbd>Esc</kbd>{' '}
          <Trans>Back</Trans>
        </span>
      </footer>
    </div>
  );
}
