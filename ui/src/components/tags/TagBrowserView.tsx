import { useLayoutEffect, useMemo, useRef, useState } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { useQuery } from '@tanstack/react-query';
import { ChevronRight, GitFork, RefreshCw } from 'lucide-react';
import { ActionInfo, dataContext, dataManager, FlowMessage, TypeId } from '@sdk';
import { useEntityBatchState } from '@src/components/entity-batch/EntityBatchHydrator';
import { iconForType, labelForType } from '@src/components/graph-view/icons/iconRegistry';
import { fetchSubgraph } from '@src/components/graph-view/graph/fetchSubgraph';
import type { GraphNodePayload } from '@src/components/graph-view/graph/loadDepGraph';
import { useContext } from '@src/hooks/useContext';
import { lastEditsSaved } from '@src/hooks/use-markdown-content';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { useHistoryNav } from '@src/navigation/use-history-nav';
import { messageLabel } from './tag-chip';
import { TagBrowserMap } from './TagBrowserMap';
import { TagMap } from './TagMap';
import {
  BrowserFooter,
  BrowserSearch,
  BrowserSwitch,
  Column,
  color,
  Namespace,
  number,
  PathBar,
  openAt,
  useBrowserDock,
  useBrowserKeys,
  useMapSize,
  useStatementLine,
  useSteadyHover,
  type OpenTag,
} from './tag-browser-parts';
import {
  indexTags,
  hasBlocks,
  itemCount,
  itemKey,
  leaf,
  outdates,
  subtagCount,
  pageOf,
  shownType,
  statementsAt,
  tagList,
  type TagBranch,
  type TagIndex,
} from './tag-browser-model';
import { useFollowRows } from './use-blocks';
import './tag-browser.css';

// Repeated leaf names can have thousands of parents. Open the page containing the selected path.
const PARENTS_PER_PAGE = 20;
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
  const { options, go } = useBrowserDock('forTagBrowser');
  const selectedPage = Math.floor(peers.indexOf(tag) / PARENTS_PER_PAGE) + 1;
  const paging = pageOf(peers, options.parents ?? String(selectedPage), PARENTS_PER_PAGE);
  const counts = new Map<string, number>();
  const names = peers.map((p) => {
    const name = index.tags.get(p.parent)?.label || t`All tags`;
    counts.set(name, (counts.get(name) ?? 0) + 1);
    return name;
  });
  const current = useRef<HTMLButtonElement>(null);
  useLayoutEffect(() => {
    current.current?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }, [tag, paging.page]);
  return (
    <Column
      className="tb-parents"
      title={peers.length > 1 ? t`Parents` : t`Parent`}
      paging={paging}
      move={(page) => go(tag.name, { ...options, parents: String(page) })}
    >
      {paging.rows.map((peer, i) => {
        const exact = peer === tag;
        const name = names[paging.start + i];
        return (
          <button
            key={peer.name}
            ref={exact ? current : undefined}
            aria-current={exact || undefined}
            title={exact ? t`Open ${name}` : t`Switch to ${peer.name}`}
            onClick={() => open(exact ? peer.parent : peer.name)}
          >
            <TagIcon />
            <bdi>{counts.get(name)! > 1 ? peer.parent || name : name}</bdi>
          </button>
        );
      })}
    </Column>
  );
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
        const at = statementsAt(item, tag)?.inBlock ? tag : null;
        if (await openAt(navigation, new TypeId(item.type, item.id), at)) return;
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
              : sender || (statements ? statementLine(statements.counts) : labelForType(type))}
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
  const steady = useSteadyHover(preview?.name, hover);
  return rows.map((tag, i) => {
    const count = itemCount(tag, type);
    return (
      <button
        key={tag.name}
        data-tag-name={tag.name}
        title={tag.name}
        className={preview === tag ? 'tb-row tb-preview' : 'tb-row'}
        style={{ color: color(i, rows.length) }}
        {...steady(tag.name)}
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
  useFollowRows((at, row) => outdates(data, at, row), refetch);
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
  const dock = useBrowserDock('forTagBrowser');
  const { navigation, name, options, go } = dock;
  const { project } = useContext();

  const { sort = 'items', q = '' } = options;
  const typeLabel = (key: string) =>
    key === FlowMessage.type ? t`Messages` : key === 'file' ? t`Files` : labelForType(key);
  const tag = index.tags.get(name);
  const projectId = options.project ?? project?.id;
  const hasProjectBlocks = useMemo(() => tag && hasBlocks(tag, projectId), [tag, projectId]);
  const isMap = options.view === 'map';
  const view = isMap ? 'map' : '';
  // Selecting a dimmed branch must not clear a map-wide filter or narrow search.
  const scope = isMap ? index.tags.get('') : tag;
  const type = options.type === 'tag' || scope?.counts.has(options.type) ? options.type : '';
  const searchType = isMap ? '' : type;
  const tags = useMemo(
    () =>
      [...index.tags.values()].filter(
        (a) => a.name && (!searchType || searchType === 'tag' || a.counts.has(searchType)),
      ),
    [index, searchType],
  );
  const open: OpenTag = (target, query = isMap ? q : '') =>
    go(target, {
      view,
      type: isMap || type === 'tag' || index.tags.get(target)?.counts.has(type) ? type : '',
      sort: options.sort,
      q: query,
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
  const noBlocks = hasProjectBlocks
    ? undefined
    : overview
      ? t`No statements in this project yet.`
      : t`No statement in this project has the tag ${name}.`;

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
          <BrowserSwitch at={isMap ? 'map' : 'tags'} name={name} noBlocks={noBlocks} />
        </div>
        <div className="tb-filters" role="group" aria-label={t`Filter by link type`}>
          {['', ...index.types].map((key) => {
            const Icon = iconForType(key);
            const count = itemCount(scope!, key);
            return (
              <button
                key={key}
                aria-pressed={type === key}
                disabled={!!key && !count && key !== type}
                onClick={() => go(name, { view, type: key, sort: options.sort, q })}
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
        <BrowserSearch
          key={name + '/' + q}
          entries={tags}
          icon="tag"
          query={q}
          open={open}
          clear={() => go(name, { ...options, q: '' })}
          words={{
            placeholder: t`Search ${number(tags.length)} tags`,
            label: t`Search tags`,
            none: t`No matching tags`,
          }}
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
      {isMap ? (
        <TagMap
          index={index}
          name={name}
          type={type}
          sort={sort}
          open={open}
          openTag={(target) => go(target, { type, sort: options.sort, q })}
        />
      ) : (
        <TagColumns index={index} tag={tag} type={type} dock={dock} open={open} />
      )}
    </div>
  );
}

function TagColumns({
  index,
  tag,
  type,
  dock,
  open,
}: {
  index: TagIndex;
  tag: TagBranch;
  type: string;
  dock: ReturnType<typeof useBrowserDock>;
  open: OpenTag;
}) {
  const { t } = useLingui();
  const { name, options, hover, setHover, go, move } = dock;
  const { sort = 'items', q = '' } = options;
  const history = useHistoryNav();
  const map = useRef<HTMLDivElement>(null);
  const size = useMapSize(map, !!name, tag);
  const back = () => (history.canGoBack ? history.goBack() : open(tag.parent));
  useBrowserKeys(map, back);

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
  const TagIcon = iconForType('tag');
  const moveRight = move('right', { branch: preview?.name ?? '' });

  return (
    <>
      <PathBar name={name} all={t`All tags`} label={t`Tag path`} back={back} open={open}>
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
      </PathBar>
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
              className="tb-primary"
              title={overview ? t`Top level` : t`Subtags`}
              paging={first}
              move={move('page', { branch: '', right: '' })}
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
              <Column className="tb-secondary" title={t`Subtags`} paging={subtags} move={moveRight}>
                <TagRows rows={subtags.rows} type={type} open={open} />
              </Column>
            ) : (
              <Column
                className={showTags ? 'tb-secondary' : 'tb-primary'}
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
      <BrowserFooter>{overview ? t`Select a tag to explore` : t`Select a tag or item to open it`}</BrowserFooter>
    </>
  );
}
