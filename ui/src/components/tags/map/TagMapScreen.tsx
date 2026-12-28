import { useLayoutEffect, useMemo, useRef, useState } from 'react';
import { useLingui } from '@lingui/react/macro';
import { keepPreviousData, useQuery, useQueryClient } from '@tanstack/react-query';
import { Check, ChevronRight, Crosshair, SquareCheck, Trash2, Undo2 } from 'lucide-react';
import { dataContext, dataManager, QueryRequest, TypeId } from '@sdk';
import { isTagEditable, Tag, type TagNode } from '@sdk/entities/tag';
import { useFollowRows, useTags } from '@sdk/react/hooks';
import { movedTag, tagIsWithin } from '@sdk/tags/grammar';
import type { GraphNodePayload, GraphPayload } from '@src/components/graph-view/graph/loadDepGraph';
import { fetchSubgraph } from '@src/components/graph-view/graph/fetchSubgraph';
import type { ValueScreenProps } from '@src/components/value-viewer/ValueViewer';
import { errorMessage } from '@src/lib/error-message';
import { DockPointer } from '@src/navigation/DockPointer';
import { TagError } from '../quick/TagError';
import { renameTag, type TagDraft } from '../quick/TagEditForm';
import { TagStatusBadge } from '../quick/TagStatusBadge';
import { TagCard } from '../TagCard';
import { ItemRows } from '../TagItemRows';
import { AddTagForm, DeleteTagDialog, TagTree, tagUnder } from '../TagTree';
import { LoadingTags, number, TagBrowserLogo, TagsFailed, TagsOnDesktop, useDockOptions } from '../tag-browser-parts';
import { itemKey, outdates, rowTags, subtagCount, type TagBranch } from '../tag-browser-model';
import { approve, unapprove } from './approve';
import {
  dropTag,
  editTag,
  layMap,
  putTags,
  settle,
  today,
  topOf,
  type LaidMap,
  type MapStatus,
  type MapTag,
  type TagMap,
} from './tag-map';
import '../tag-browser.css';
import './tag-map.css';

/** In the address, a name being typed at the top: an option with no text is not kept. */
const TOP = '*';

/** The map's things that are there, by typeid, as the tag graph has them. */
async function readThings(ids: string[]): Promise<Map<string, GraphNodePayload>> {
  const types = new Map<string, string[]>();
  for (const { type, id } of ids.map((key) => new TypeId(key))) types.set(type, [...(types.get(type) ?? []), id]);
  const found = await Promise.all(
    [...types].map(async ([type, operands]) => {
      const query = { match: { op: '$IN', operands: ['id', operands] } };
      const rows = await dataManager.query(new QueryRequest({ type, query, name: `tag map: ${type}` }));
      return rows.map((row) => {
        const { title, name } = row as { title?: string | null; name?: string | null };
        return { type, id: row.id, label: title || name || row.id } as GraphNodePayload;
      });
    }),
  );
  return new Map(found.flat().map((node) => [itemKey(node), node]));
}

/** The map over the tags its project has, following what changes in either. */
function useLaidMap(map: TagMap, busy: boolean) {
  const { tags: tree, error } = useTags(map.project);
  const root = useMemo(() => topOf(today(map.tags, tree ?? [])), [map, tree]);
  const read = { staleTime: 0, retry: false, refetchOnWindowFocus: false, placeholderData: keepPreviousData };
  const graph = useQuery({
    ...read,
    queryKey: ['tags', 'map', root],
    queryFn: async (): Promise<GraphPayload> => (await fetchSubgraph('tag', root ? { root } : {})) ?? {},
    enabled: !!tree,
  });
  // With those already approved: an approval moves them, and nothing is read again.
  const ids = useMemo(
    () => [...new Set(map.tags.flatMap((tag) => [...tag.items, ...(tag.approved ?? [])]))].sort(),
    [map],
  );
  const things = useQuery({ ...read, queryKey: ['tags', 'map', 'things', ids], queryFn: () => readThings(ids) });
  const laid = useMemo(
    () => (tree && graph.data && things.data ? layMap(map, tree, graph.data, things.data) : null),
    [map, tree, graph.data, things.data],
  );
  useFollowRows((at, row) => {
    // While it saves, no: that is read once, when it is done. Tags have their own reader, `useTags`.
    if (busy || !laid || at.type === Tag.type) return false;
    const ours = ((row as { project_id?: string | null })?.project_id ?? null) === map.project;
    const known = laid.index.items.has(itemKey(at));
    return (
      (known || (ours && rowTags(row ?? {}).some((tag) => laid.index.tags.has(tag)))) &&
      outdates(laid.index, at, row, root)
    );
  }, graph.refetch);
  return { laid, tree, error: error ?? graph.error ?? things.error };
}

export default function TagMapScreen({ value, change }: ValueScreenProps) {
  const map = useMemo(() => {
    const said = value as Partial<TagMap>;
    const tags = (said.tags ?? []).map((tag) => ({ ...tag, items: tag.items ?? [] }));
    return { subject: said.subject ?? '', project: said.project ?? null, noun: said.noun ?? 'documents', tags };
  }, [value]);
  if (!dataContext.caps.localFiles) return <TagsOnDesktop />;
  return (
    <TagMapView
      map={map}
      change={(edit) => change((now) => ({ ...(now as TagMap), tags: edit((now as TagMap).tags ?? []) }))}
    />
  );
}

type Busy = { done: number; of: number } | null;

function TagMapView({ map, change }: { map: TagMap; change: (edit: (tags: MapTag[]) => MapTag[]) => Promise<void> }) {
  const [busy, setBusy] = useState<Busy>(null);
  const { laid, tree, error } = useLaidMap(map, !!busy);
  const client = useQueryClient();
  if (laid)
    return <LaidTags {...{ map, laid, busy, setBusy }} change={(edit) => change((tags) => edit(today(tags, tree!)))} />;
  return error ? <TagsFailed onRetry={() => void client.invalidateQueries({ queryKey: ['tags'] })} /> : <LoadingTags />;
}

function LaidTags({
  map,
  laid,
  change,
  busy,
  setBusy,
}: {
  map: TagMap;
  laid: LaidMap;
  change: (edit: (tags: MapTag[]) => MapTag[]) => Promise<void>;
  busy: Busy;
  setBusy: (busy: Busy) => void;
}) {
  const { t } = useLingui();
  const { navigation, options, open } = useDockOptions();
  const client = useQueryClient();
  const { root, rows, index, tags, left, approved, statusOf, mapOnly, todo } = laid;
  const all = [...tags.keys()];
  const top = index.tags.get('')!;
  const isNew = (name: string) => statusOf(name) === 'new';
  const count = (status: MapStatus) => all.filter((name) => statusOf(name) === status).length;
  const fresh = count('new');
  const things = (n: number) => `${number(n)} ${n === 1 ? map.noun.replace(/s$/, '') : map.noun}`;

  const selected = options.node ?? null;
  const [opened, setOpened] = useState<string | null>(selected);
  const [query, setQuery] = useState('');
  const [failed, setFailed] = useState<ReadonlyMap<string, ReadonlyMap<string, string>>>(new Map());
  const [error, setError] = useState<string | null>(null);
  const [deleting, setDeleting] = useState<TagBranch | null>(null);

  const main = useRef<HTMLElement>(null);
  useLayoutEffect(() => {
    const list = main.current!;
    const at = selected && list.querySelector(`[data-tag="${CSS.escape(selected)}"]`);
    if (at) at.scrollIntoView({ block: at.hasAttribute('data-head') ? 'start' : 'nearest' });
    else if (!selected && !list.querySelector('form')) list.scrollTop = 0; // a tag being edited stays in sight
  }, [selected, opened]);

  // ── what is shown ──
  const filter = count(options.status as MapStatus) ? options.status : ''; // the last new one was approved: all of them
  const fits = (name: string) => !filter || statusOf(name) === filter;
  const under = (tag: TagBranch): TagBranch[] => tag.children.flatMap((kid) => [kid, ...under(kid)]);
  const shown = (tag: TagBranch) => fits(tag.name) || under(tag).some(({ name }) => fits(name));

  // ── add a tag, on the map only ──
  const adding = options.adding === TOP ? '' : (options.adding ?? null);
  const [child, setChild] = useState('');
  const childName = adding === null ? '' : tagUnder(adding, child);
  const refuse = (name: string, was?: string) => {
    const [head] = name.split('.');
    const why = laid.taken(name, was);
    if (why === 'map') return t`${name} is already on this map. Use another name.`;
    if (why === 'project') return t`${name} is already a tag of this project. Use another name.`;
    return why ? t`“${head}” is Flowpad’s own. Use another name.` : undefined;
  };

  const reason = ([id, why]: [string, string]) => `${index.items.get(id)?.label ?? id}: ${why}`;
  async function run(work: () => Promise<unknown>) {
    setError(null);
    try {
      await work();
    } catch (e) {
      setError(errorMessage(e, t`Could not save tag`));
    }
  }
  /** A change to many things: what they carry is read once, when it is done. */
  async function saving<T>(work: (progress: (done: number, of: number) => void) => Promise<T>): Promise<T> {
    setBusy({ done: 0, of: 0 });
    try {
      return await work((done, of) => setBusy({ done, of }));
    } finally {
      // The things themselves are the same.
      await client.invalidateQueries({ queryKey: ['tags'], predicate: ({ queryKey }) => queryKey[2] !== 'things' });
      setBusy(null);
    }
  }
  const add = () =>
    run(async () => {
      const color = index.tags.get(adding === root ? '' : adding)?.color ?? null;
      await change((now) => [...now, { name: childName, color, items: [] }]);
      setChild('');
      open({ adding: null, node: childName });
    });
  const remove = ({ name, parent }: TagBranch) =>
    run(async () => {
      if (!isNew(name)) {
        await Tag.remove(name, { project: map.project, detach: true });
        // What carries it keeps the name, and then it stays here: used, and not defined.
        if ((await Tag.tree(map.project)).some((tag: TagNode) => tag.name === name)) return open({ node: name });
      }
      await change((now) => dropTag(now, name));
      open({ node: parent || root || null });
    });
  const save = (names: string[]) =>
    run(async () => {
      const did = await saving((progress) => approve(laid, names, map.project, progress));
      setFailed(did.failed);
      await change((now) => settle(now, did)); // the tags are read as on their things by now, so no count drops
    });
  const undo = (back: MapTag[]) =>
    run(() =>
      saving(async (progress) => {
        // The map first: if this is cut off, it says what a tag is not on any more, and Approve finishes it.
        await change((now) =>
          putTags(
            now,
            back.map((tag) => ({ ...tag, approved: null })),
          ),
        );
        const failed = await unapprove(back, map.project, progress);
        if (!failed.size) return;
        await change((now) =>
          putTags(
            now,
            back.filter(({ name }) => failed.has(name)),
          ),
        );
        throw new Error([...new Map([...failed.values()].flatMap((why) => [...why]))].map(reason).join('\n'));
      }),
    );
  /** `own`, the project's (`laid.owned`), are renamed there; the new ones only in the map, `name` with what `draft` says. */
  const move = (own: string[], name: string, next: string, draft: TagDraft | null) => {
    const work = async () => {
      for (const one of own) await renameTag(one, movedTag(one, name, next), map.project);
      if (mapOnly(name)) await change((now) => editTag(now, name, next, draft, mapOnly));
      if (selected) open({ node: movedTag(selected, name, next) });
    };
    return own.length ? saving(work) : work();
  };

  function select(name: string) {
    setOpened(name);
    open({ node: name || null });
    if (!name) main.current!.scrollTop = 0;
  }

  const canChange = (tag: TagBranch) => isTagEditable({ ...tag, id: tag.entityId });

  const fresher = <span className="basis-badge tag-map-new">{t`new`}</span>;
  const badge = (name: string) => {
    const status = statusOf(name);
    return status === 'new' ? fresher : <TagStatusBadge status={status} />;
  };

  // ── approve, and take it back ──
  const waitsOf = (name: string) => todo.filter((one) => tagIsWithin(one, name));
  const approveText = (n: number) => (n > 1 ? t`Approve ${number(n)}` : t`Approve`);
  const approveTag = (name: string) => {
    select(name);
    void save(waitsOf(name));
  };
  /** One click on a tag's mark: approve a new one, or take back what was approved here. */
  const quick = (name: string) => {
    const mark = (what: string, text: string, icon: React.ReactNode, act: () => void) => (
      <button className="tag-quick" aria-label={text} title={text} data-testid={`tag-map-${what}`} onClick={act}>
        {icon}
      </button>
    );
    if (busy) return null;
    if (isNew(name)) return mark('check', approveText(waitsOf(name).length), <SquareCheck />, () => approveTag(name));
    const back = laid.undo(name);
    if (!back.length) return null;
    // A group above that goes too is not counted, as in Approve.
    const n = back.filter((tag) => tagIsWithin(tag.name, name)).length;
    return mark('undo', n > 1 ? t`Undo approve ${number(n)}` : t`Undo approve`, <Undo2 />, () => void undo(back));
  };

  // ── a tag: its card, or the head of those under it ──
  function card(tag: TagBranch) {
    const { name } = tag;
    const head = tag.children.length > 0;
    const isOpen = opened === name && !head;
    const waits = name === root ? 0 : waitsOf(name).length; // the root's are Approve all
    const missing = left.get(name);
    const gone = busy ? 0 : (tags.get(name)?.items ?? []).filter((id) => !index.items.has(id)).length;
    const deletable = isNew(name) || (!!tag.entityId && canChange(tag));
    const toggle = () => {
      setOpened(isOpen ? null : name);
      if (selected !== name) open({ node: name });
    };
    return (
      <div
        key={name}
        className="tag-map-card"
        data-tag={name}
        data-testid="tag-map-card"
        data-status={statusOf(name) ?? ''}
        data-head={head || undefined}
        data-on={selected === name}
      >
        <TagCard
          tag={tag}
          type=""
          onEditing={(editing) => {
            if (!editing) return;
            setOpened(null);
            open({ node: name });
          }}
          place={{
            badge: isNew(name) ? fresher : undefined,
            busy: !!busy,
            quick: quick(name),
            corner: deletable && (
              <button
                className="tag-card-icon -me-1 ms-auto"
                aria-label={t`Delete`}
                title={t`Delete`}
                disabled={!!busy}
                data-testid="tag-map-delete"
                onClick={() => setDeleting(tag)}
              >
                <Trash2 />
              </button>
            ),
            form: {
              project: map.project,
              rename: {},
              refuse: (next) => refuse(next, name),
              onSaved: (next) => open({ node: next }),
              unsaved: mapOnly(name)
                ? (next, draft) => move(next === name ? [] : laid.owned(name), name, next, draft)
                : undefined,
            },
            row: (
              <>
                {head ? (
                  <div className="tb-counts">
                    <span>
                      {number(subtagCount(tag))} {subtagCount(tag) === 1 ? t`subtag` : t`subtags`}
                    </span>
                    <span>{things(tag.items.size)}</span>
                  </div>
                ) : tag.items.size ? (
                  <button className="tag-map-docs" aria-expanded={isOpen} data-testid="tag-map-docs" onClick={toggle}>
                    <ChevronRight />
                    {things(tag.items.size)}
                  </button>
                ) : (
                  <span className="tag-map-docs">{things(0)}</span>
                )}
                {!!waits && (
                  <button
                    className="tag-map-go"
                    disabled={!!busy}
                    data-testid="tag-map-approve"
                    title={waits > 1 ? t`Saves the new tags here` : t`Saves the tag, and the new tags above it`}
                    onClick={() => approveTag(name)}
                  >
                    <Check />
                    {approveText(waits)}
                  </button>
                )}
              </>
            ),
            children: (
              <>
                {!isNew(name) && !busy && missing && (
                  <TagError
                    error={[
                      t`Not on ${things(missing.length)} yet. Approve again to finish.`,
                      ...[...(failed.get(name) ?? [])].map(reason),
                    ].join('\n')}
                  />
                )}
                {!!gone && <TagError error={t`${things(gone)} not there any more.`} />}
                {isOpen && !!tag.items.size && (
                  <div className="tag-map-things">
                    <ItemRows items={[...tag.items]} tag={name} tint={tag.color ?? 'var(--tag-accent)'} ownTab />
                  </div>
                )}
              </>
            ),
          }}
        />
      </div>
    );
  }

  const filters: { status: string; name: React.ReactNode; count: number }[] = [
    { status: '', name: t`All`, count: all.length },
    { status: 'new', name: fresher, count: fresh },
    ...(['stated', 'proposed', 'agreed'] as const)
      .map((status) => ({ status, name: <TagStatusBadge status={status} />, count: count(status) }))
      .filter(({ status, count: n }) => n || status !== 'agreed'),
  ];
  const said = busy
    ? busy.of
      ? t`Saving: ${number(busy.done)} of ${things(busy.of)}`
      : t`Saving…`
    : fresh
      ? t`${number(fresh)} new, not saved until you approve`
      : t`All ${number(all.length)} tags are saved`;

  return (
    <div className="tag-browser tag-map" data-testid="tag-map">
      <header>
        <div className="tb-brand">
          <TagBrowserLogo />
          <h1 dir="auto" title={map.subject}>
            {map.subject}
          </h1>
        </div>
        <button
          className="tb-icon"
          aria-label={t`Open in Tag Browser`}
          title={t`Open in Tag Browser`}
          data-testid="tag-map-browser"
          onClick={() => navigation.openDock(DockPointer.forTagBrowser(mapOnly(root) ? '' : root))}
        >
          <Crosshair />
        </button>
        <div className="tb-filters" role="group" aria-label={t`Filter by status`}>
          {filters.map(({ status, name, count: n }) => (
            <button
              key={status}
              aria-pressed={filter === status}
              disabled={!n}
              data-testid={`tag-map-filter-${status || 'all'}`}
              onClick={() => open({ status: status || null })}
            >
              {name}
              <small>{number(n)}</small>
            </button>
          ))}
        </div>
        {!!todo.length && (
          <button
            className="tag-map-all"
            disabled={!!busy}
            data-testid="tag-map-approve-all"
            onClick={() => {
              select('');
              void save(todo);
            }}
          >
            <Check />
            {t`Approve all ${number(todo.length)}`}
          </button>
        )}
      </header>
      <TagError error={error} />
      <div className="tag-map-body">
        <TagTree
          root={root}
          rows={rows.filter(({ name }) => shown(index.tags.get(name)!))}
          index={index}
          selected={selected}
          query={query}
          onQuery={setQuery}
          adding={adding}
          onSelect={select}
          onAdd={(name) => open({ adding: name || TOP })}
          badge={badge}
          quick={quick}
          moves={{
            project: map.project,
            // A form that is open would lose what is typed in it.
            can: (name) => !busy && canChange(index.tags.get(name)!) && !main.current!.querySelector('form'),
            taken: (next, name) => !!laid.taken(next, name),
            plan: (name, next) => {
              const own = laid.owned(name);
              return { saved: !!own.length, run: () => move(own, name, next, null) };
            },
          }}
          rowClass={(name) => `${isNew(name) ? 'tag-map-dash' : ''} ${fits(name) ? '' : 'tag-map-dim'}`}
        >
          <AddTagForm
            name={childName}
            text={child}
            onText={setChild}
            onAdd={() => void add()}
            onCancel={() => open({ adding: null })}
            error={childName ? refuse(childName) : undefined}
          />
        </TagTree>
        <main ref={main}>
          {root && fits(root) && <section>{card({ ...top, name: root })}</section>}
          {top.children.filter(shown).map((tag) => (
            <section key={tag.name} data-one={!tag.children.length || undefined}>
              {[tag, ...under(tag).filter(({ name }) => fits(name))].map(card)}
            </section>
          ))}
        </main>
      </div>
      <footer>
        <p data-testid="tag-map-said">
          {said}
          {!busy && !!fresh && !!approved.size && t` · ${number(approved.size)} saved`}
        </p>
      </footer>
      <DeleteTagDialog
        open={!!deleting}
        description={
          deleting && isNew(deleting.name)
            ? t`Take this tag off the map. Nothing of it was saved.`
            : t`Remove this tag's assignments and disable matching automations. Messages are kept. Documents keep the name.`
        }
        onClose={() => setDeleting(null)}
        onDelete={() => deleting && void remove(deleting)}
      />
    </div>
  );
}
