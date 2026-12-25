import { memo, useMemo, useRef, useState, type ReactNode } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { ChevronRight, RefreshCw, TriangleAlert } from 'lucide-react';
import { dataContext, TypeId } from '@sdk';
import { iconForType } from '@src/components/graph-view/icons/iconRegistry';
import { drawInline } from '@src/components/milkdown-editor/plugins/fence-render/renderers/inline-markdown';
import { basisWords } from '@src/components/milkdown-editor/plugins/fence-render/renderers/lw-schema';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { useHistoryNav } from '@src/navigation/use-history-nav';
import { humanizeType } from '@src/utils/humanize';
import { blockArea, blocksUnder, linkKind, usersOf, type BlockIndex, type PlacedBlock } from './block-index';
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
import { TagBrowserMap } from './TagBrowserMap';
import { leaf, pageOf, searchKey, type StatementCounts } from './tag-browser-model';
import { useBlocks } from './use-blocks';
import './tag-browser.css';

const BLOCK = 'statement_doc'; // the type whose icon a block has

/** What comes in on the left of a block and goes out on its right. */
const LOGO: [number, number, string][] = [
  [5, 8, 'iris'],
  [5, 28, 'sky'],
  [31, 8, 'amber'],
  [31, 28, 'jade'],
];

function countsOf({ block }: PlacedBlock): StatementCounts {
  const counts: StatementCounts = { stated: 0, proven: 0, proposed: 0, unmarked: 0 };
  for (const { basis } of block.statements) counts[basis ?? 'unmarked'] += 1;
  return counts;
}

/**
 * Blocks as rows. `area` is where they are read from: a block there goes by its short name, another by its whole path.
 * Without it (all blocks) each says where it is instead of what it holds.
 */
function BlockRows({
  index,
  tags,
  area,
  users,
  leads,
  preview,
  open,
  hover,
}: {
  index: BlockIndex;
  tags: string[];
  area?: string;
  /** Say how many blocks use each. */
  users?: boolean;
  /** Mark the ones that lead on to more blocks. */
  leads?: boolean;
  preview?: string;
  open: OpenTag;
  hover?: (tag: string) => void;
}) {
  const { t } = useLingui();
  const { go: openTag } = useBrowserDock('forTagBrowser');
  const statementLine = useStatementLine();
  const steady = useSteadyHover(preview, hover);
  const [BlockIcon, TagIcon] = [iconForType(BLOCK), iconForType('tag')];
  if (!tags.length)
    return (
      <p className="tb-none">
        <Trans>Nothing</Trans>
      </p>
    );
  return tags.map((tag, i) => {
    const placed = index.blocks.get(tag);
    // What a block depends on may also be a tag of a doc, or of another project, or be gone.
    const missing = linkKind(index, tag) === 'missing';
    const Icon = placed ? BlockIcon : missing ? TriangleAlert : TagIcon;
    const count = usersOf(index, tag).length;
    const where = blockArea(tag);
    const short = area === undefined || where === area;
    return (
      <button
        key={tag}
        data-tag-name={tag}
        title={missing ? t`No statement has the tag ${tag}` : tag}
        className={preview === tag ? 'tb-row tb-item tb-preview' : 'tb-row tb-item'}
        style={{ color: missing ? 'var(--tb-muted)' : color(i, tags.length) }}
        disabled={missing}
        {...steady(tag)}
        onClick={() => (placed ? open(tag) : openTag(tag, {}))}
      >
        <Icon />
        <span>
          <b dir="auto">{short ? humanizeType(leaf(tag)) : tag.split('.').map(humanizeType).join(' / ')}</b>
          <small dir="auto">
            {missing
              ? t`Not found`
              : !placed
                ? t`Tag`
                : area === undefined && where
                  ? where
                  : statementLine(countsOf(placed))}
          </small>
        </span>
        {users && <small>{count ? number(count) : '–'}</small>}
        {leads && count > 0 && <ChevronRight />}
      </button>
    );
  });
}

/** Drawn once per text: a redraw would drop what is selected in it. */
const Sentence = memo(({ text }: { text: string }) => (
  <span
    dir="auto"
    ref={(node) => {
      if (node) drawInline(node, text);
    }}
  />
));

/** The block itself: what it says, and the way to it in its doc. */
function BlockCard({ placed }: { placed: PlacedBlock }) {
  const { t } = useLingui();
  const words = basisWords();
  const { navigation } = useDockNavigation();
  const [failed, setFailed] = useState(false);
  const Icon = iconForType(BLOCK);
  const { tag, statements } = placed.block;
  const openDoc = async () => setFailed(!(await openAt(navigation, new TypeId('markdown', placed.doc_id), tag)));
  return (
    <>
      <h2>{humanizeType(leaf(tag))}</h2>
      <code dir="ltr">{tag}</code>
      <ol>
        {statements.map(({ text, basis }, i) => (
          <li key={i}>
            <span className="tb-num">{number(i + 1)}</span>
            <Sentence text={text} />
            {basis && (
              <span className="tb-basis" data-basis={basis}>
                {words[basis]}
              </span>
            )}
          </li>
        ))}
      </ol>
      <button className="tb-open" data-testid="block-browser-open" onClick={() => void openDoc()}>
        <Icon />
        <bdi>{failed ? t`Couldn’t open the document. Refresh and try again.` : t`Open in ${placed.doc_title}`}</bdi>
      </button>
    </>
  );
}

const Note = ({ children }: { children: ReactNode }) => (
  <div className="grid h-full place-content-center gap-1 p-6 text-center" role="status">
    {children}
  </div>
);

export function BlockBrowserView() {
  const { currentDock } = useDockNavigation();
  const { data, refetch, isFetching } = useBlocks({ project: currentDock?.options?.project });
  if (!dataContext.caps.localFiles)
    return (
      <Note>
        <Trans>Statements are available on your desktop.</Trans>
      </Note>
    );
  if (data) return <Browser index={data} refresh={() => void refetch()} busy={isFetching} />;
  return (
    <Note>
      {isFetching ? (
        <Trans>Loading statements…</Trans>
      ) : (
        <button onClick={() => void refetch()}>
          <Trans>Couldn’t load statements. Try again</Trans>
        </button>
      )}
    </Note>
  );
}

function Browser({ index, refresh, busy }: { index: BlockIndex; refresh: () => void; busy: boolean }) {
  const { t } = useLingui();
  const { name, options, hover, setHover, go, move } = useBrowserDock('forBlockBrowser');
  const history = useHistoryNav();
  const { q = '' } = options;
  const sort = options.sort === 'name' ? 'name' : 'used';
  const placed = index.blocks.get(name);
  const under = useMemo(() => blocksUnder(index, name, sort), [index, name, sort]);
  const entries = useMemo(
    () => [...index.blocks.keys()].map((tag) => ({ name: tag, search: searchKey(tag) })),
    [index],
  );
  const map = useRef<HTMLDivElement>(null);
  const size = useMapSize(map, !!placed, name);

  const open: OpenTag = (target, query = '') => go(target, { sort: options.sort, q: query });
  const back = () => (history.canGoBack ? history.goBack() : open(blockArea(name)));
  useBrowserKeys(map, back);

  if (!under.all.length)
    return (
      <Note>
        {busy ? (
          <Trans>Loading statements…</Trans>
        ) : name ? (
          <>
            <p>
              <Trans>No statement in this project has the tag {name}.</Trans>
            </p>
            <button className="text-primary" onClick={() => open('')}>
              <Trans>All statements</Trans>
            </button>
          </>
        ) : (
          <>
            <p>
              <Trans>No statements in this project yet.</Trans>
            </p>
            <p className="text-muted-foreground">
              <Trans>Add statements to a document to see them here.</Trans>
            </p>
          </>
        )}
      </Note>
    );

  const left = pageOf(placed ? placed.block.depends_on : under.base, options.page, size.items);
  // In a list the right side follows the row under the pointer; there is no room for it when the pane is narrow.
  const preview =
    placed || size.narrow ? undefined : (left.rows.find((tag) => tag === (hover || options.branch)) ?? left.rows[0]);
  const users = usersOf(index, placed ? name : (preview ?? ''));
  const right = pageOf(users, preview && preview !== options.branch ? undefined : options.right, size.items);
  const area = placed ? blockArea(name) : name || undefined;

  return (
    <div className="tag-browser" data-testid="block-browser">
      <header>
        <div className="tb-brand">
          <svg viewBox="0 0 36 36" fill="none" aria-hidden="true" strokeWidth="3.5" strokeLinecap="round">
            {LOGO.map(([x, y, tint]) => (
              <g key={tint} style={{ color: `var(--tb-${tint})` }}>
                <path
                  d={`M${x} ${y}C${x < 18 ? 12 : 24} ${y} ${x < 18 ? 10 : 26} 18 ${x < 18 ? 15 : 21} 18`}
                  stroke="currentColor"
                />
                <circle cx={x} cy={y} r="3.2" fill="currentColor" />
              </g>
            ))}
            <rect x="13" y="13" width="10" height="10" rx="2.5" fill="currentColor" />
          </svg>
          <h1>
            <Trans>Statement browser</Trans>
          </h1>
          <Namespace name={name} />
          <BrowserSwitch at="blocks" name={name} />
        </div>
        <BrowserSearch
          key={name + '/' + q}
          entries={entries}
          icon={BLOCK}
          query={q}
          open={open}
          clear={() => go(name, { ...options, q: '' })}
          words={{
            placeholder: t`Search statements by tag`,
            label: t`Search statements`,
            none: t`No matching statements`,
          }}
        />
        <button
          className="tb-icon"
          aria-label={t`Refresh statements`}
          title={t`Refresh statements`}
          disabled={busy}
          onClick={refresh}
        >
          <RefreshCw />
        </button>
      </header>
      <PathBar name={name} all={t`All statements`} label={t`Statement path`} back={back} open={open}>
        {!placed && (
          <select
            aria-label={t`Sort statements`}
            value={sort}
            onChange={(e) => go(name, { q, sort: e.target.value === 'name' ? 'name' : '' })}
          >
            <option value="used">
              <Trans>Most used</Trans>
            </option>
            <option value="name">
              <Trans>A to Z</Trans>
            </option>
          </select>
        )}
      </PathBar>
      <div ref={map} className="tb-map" data-overview={!placed} data-block={!!placed}>
        {/* Another shape of map measures itself anew. */}
        <TagBrowserMap key={placed ? 'block' : 'list'}>
          {placed ? (
            <>
              <Column className="tb-primary" title={t`Depends on`} paging={left} move={move('page', {})}>
                <BlockRows index={index} tags={left.rows} area={area} open={open} />
              </Column>
              <section className="tb-origin tb-block">
                {left.total > 0 && <div className="tb-hub tb-in" />}
                <BlockCard key={name} placed={placed} />
                {users.length > 0 && <div className="tb-hub" />}
              </section>
            </>
          ) : (
            <>
              <section className="tb-origin">
                <h2>{name ? humanizeType(leaf(name)) : t`All statements`}</h2>
                {name && <code dir="ltr">{name}</code>}
                <div className="tb-counts">
                  <span>
                    {number(under.statements)} {under.statements === 1 ? t`statement` : t`statements`}
                  </span>
                  <span>
                    {number(under.docs)} {under.docs === 1 ? t`doc` : t`docs`}
                  </span>
                </div>
                <div className="tb-hub" />
              </section>
              <Column
                className="tb-primary"
                title={t`Base statements`}
                paging={left}
                move={move('page', { branch: '', right: '' })}
              >
                <BlockRows
                  index={index}
                  tags={left.rows}
                  area={area}
                  users
                  leads
                  preview={preview}
                  open={open}
                  hover={preview ? setHover : undefined}
                />
              </Column>
            </>
          )}
          {(placed || preview) && (
            <Column
              className="tb-secondary"
              title={t`Used by`}
              paging={right}
              move={move('right', { branch: preview ?? '' })}
            >
              <BlockRows index={index} tags={right.rows} area={area} leads open={open} />
            </Column>
          )}
        </TagBrowserMap>
      </div>
      <BrowserFooter>
        <Trans>Select a tag to see its statements</Trans>
      </BrowserFooter>
    </div>
  );
}
