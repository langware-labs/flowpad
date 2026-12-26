import { useEffect, useMemo, useState } from 'react';
import { ChevronDown, Loader2, Ellipsis, Play, RotateCw, Tags, Zap } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { FlowMessage, QueryFilter, QueryRequest, Tag, tagIsWithin, TypeId } from '@sdk';
import type { MessageClassification, MessageClassificationSettings } from '@sdk/entities/flow-message';
import { useEntitiesQuery } from '@src/hooks/entity-hooks';
import { useEntity } from '@src/hooks/entity-hooks/useEntity';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { DockPointer } from '@src/navigation/DockPointer';
import { Button } from '@src/components/ui/button';
import { Checkbox } from '@src/components/ui/checkbox';
import { Switch } from '@src/components/ui/switch';
import { IfThenLine } from '@src/components/automations/IfThenLine';
import { useAutomationWords } from '@src/components/automations/automation-words';
import { ConfirmDialog } from '@src/components/ui/confirm-dialog';
import { Dialog, DialogContent, DialogTitle } from '@src/components/ui/dialog';
import { ConversationPanel } from '@src/components/conversation/ConversationPanel';
import { errorMessage } from '@src/lib/error-message';
import { cn } from '@src/lib/utils';
import {
  classificationSettingsKey,
  streamInboxTagsQuery,
  treeRows,
  useClassificationSettings,
  useTagAutomations,
} from './MessageTags';
import { TagOffIcon } from './TagOffIcon';
import { KindValue } from '@src/components/value-viewer/KindValue';
import { ClassifyDialog, useClassifyRun } from './ClassifyTable';
import { messageLabel, TagChip } from './tag-chip';
import { tagReturnContext } from './message-tag-navigation';

import {
  DropdownMenu,
  DropdownMenuTrigger,
  DropdownMenuContent,
  DropdownMenuItem,
} from '@src/components/ui/dropdown-menu';
import { fetchSubgraph } from '@src/components/graph-view/graph/fetchSubgraph';
import { RESERVED_TAG_ROOTS } from '@sdk/entities/tag';
import { useFollowRows } from '@sdk/react/hooks';
import { indexStreamInboxTags, outdates } from './tag-browser-model';
import { TagMap } from './TagMap';
import { TagMark, draftChanged, saveTagDetails, type TagDraft } from './quick/TagEditForm';
import { ModeSwitch, TagBrowserLogo } from './tag-browser-parts';
import { StreamInboxTagTree, StreamInboxTagEditor } from './StreamInboxTagEditor';
import './tag-browser.css';
import './StreamInboxTags.css';

const recentMessagesQuery = new QueryRequest({
  type: FlowMessage.type,
  name: 'tags:try-messages',
  query: new QueryFilter({ limit: 30, order_by: { created_date: 'desc' } }),
});

/** The classification tree under the stream_inbox root: build it, say what each tag means, and try it on a message. */
export function StreamInboxTags() {
  const { t } = useLingui();
  const { navigation, currentDock } = useDockNavigation();
  const options = currentDock?.options ?? {};
  const open = (patch: Record<string, string | null>) => {
    if (!currentDock) return;
    navigation.openDock(Object.entries(patch).reduce((dock, [key, value]) => dock.withOption(key, value), currentDock));
  };
  const queryClient = useQueryClient();
  const { data: tags, refetch, isLoading, isError } = useEntitiesQuery<Tag>(streamInboxTagsQuery);
  const { settings, root } = useClassificationSettings();
  const rulesOf = useTagAutomations();
  const words = useAutomationWords();
  const byName = useMemo(() => {
    const definitions = new Map<string, Tag>();
    for (const tag of tags ?? []) {
      if (tag.name && !tag.deprecated && !tag.system) definitions.set(tag.name, tag);
    }
    return definitions;
  }, [tags]);
  const rows = useMemo(() => treeRows([...byName.keys()], root), [byName, root]);
  const selected = options.node || null;
  const row = (selected && byName.get(selected)) || null;
  const rules = selected ? rulesOf(selected) : [];
  const [error, setError] = useState<string | null>(null);

  const map = options.view === 'map';
  const [query, setQuery] = useState('');
  // The definition query owns the tree. Only message counts need the binding graph.
  const bindings = useQuery({
    queryKey: ['tags', 'stream-inbox-bindings', root],
    queryFn: () => fetchSubgraph('tag', { root }),
    enabled: !!settings,
    refetchOnWindowFocus: false,
    retry: false,
  });
  const index = useMemo(
    () => indexStreamInboxTags(root, rows, byName, bindings.data),
    [root, rows, byName, bindings.data],
  );
  useFollowRows((at, value) => at.type === FlowMessage.type && outdates(index, at, value), bindings.refetch);

  const [edit, setEdit] = useState<TagDraft | null>(null);
  const [iconOpen, setIconOpen] = useState(false);
  const [mapEditing, setMapEditing] = useState(false);
  const [saved, setSaved] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);
  const [deleting, setDeleting] = useState<Tag | null>(null);
  const [rename, setRename] = useState<string | null>(null);
  const stored: TagDraft = {
    title: row?.title ?? '',
    description: row?.description ?? '',
    color: row?.color ?? null,
    iconKey: row?.icon_key ?? null,
    status: row?.status ?? null,
  };
  const draft = edit ?? stored;
  const dirty = !!edit && draftChanged(draft, stored);
  const blocked = dirty || iconOpen || mapEditing;
  const editable =
    !!selected && (!!row || (tagIsWithin(selected, root) && !RESERVED_TAG_ROOTS.has(selected.split('.')[0])));
  useEffect(() => {
    setEdit(null);
    setIconOpen(false);
    setSaved(null);
    setRename(null);
    setError(null);
  }, [selected, map]);

  const refresh = async (referencesChanged = false) => {
    setRevision((n) => n + 1);
    if (referencesChanged) {
      void queryClient.invalidateQueries({ queryKey: ['automations', 'overview'] });
      void bindings.refetch();
    }
    await refetch();
  };
  const save = useMutation({
    mutationFn: async () => {
      if (!editable || !selected) return;
      if (rename !== null) {
        await Tag.rename(selected, rename.trim());
      } else {
        await saveTagDetails({ name: selected }, draft, { streamInbox: true });
      }
      await refresh(rename !== null);
    },
    onSuccess: () => {
      setEdit(null);
      setError(null);
      if (rename !== null) {
        open({ node: rename.trim() });
        setRename(null);
      } else setSaved(selected);
    },
    onError: (e) => setError(errorMessage(e, t`Could not save tag`)),
  });
  // ── tree: add a child ──
  const adding = options.adding ?? null;
  const [child, setChild] = useState('');
  const childName =
    adding && child.trim()
      ? `${adding}.${child
          .trim()
          .toLowerCase()
          .replace(/[^a-z0-9_-]+/g, '-')}`
      : '';
  const addChild = useMutation({
    mutationFn: async () => {
      await Tag.define(childName, { title: childName.split('.').at(-1), stream_inbox: true });
      await refresh();
      return childName;
    },
    onSuccess: (created) => {
      setChild('');
      setQuery('');
      open({ adding: null, node: created });
    },
    onError: (e) => setError(errorMessage(e, t`Could not add tag`)),
  });

  const updateSettings = async (patch: Partial<MessageClassificationSettings>) => {
    try {
      queryClient.setQueryData(classificationSettingsKey, await FlowMessage.classificationSettings(patch));
    } catch (e) {
      setError(errorMessage(e, t`Could not save classification settings`));
    }
  };

  return (
    <section className="stream-inbox-tags tag-browser" data-testid="stream-inbox-tags-page">
      <header>
        <div className="tb-brand">
          <TagBrowserLogo />
          <h1>
            <Trans>Stream Inbox tags</Trans>
          </h1>
          <ModeSwitch
            at={map ? 'map' : 'tags'}
            disabled={blocked || save.isPending}
            onChange={(next) => navigation.setOption('view', next ? 'map' : null)}
          />
        </div>
        {settings && (
          <>
            <div className="flex items-center gap-2 text-[13px]">
              <Switch
                checked={settings.enabled}
                onCheckedChange={(enabled) => void updateSettings({ enabled })}
                aria-label={t`Classify arriving messages`}
                data-testid="message-classification-enabled"
              />
              <button
                type="button"
                disabled={!settings.trigger_id}
                data-testid="message-classifier-automation"
                onClick={() => navigation.openDock(DockPointer.forAutomations({ trigger: settings.trigger_id }))}
              >
                <IfThenLine when={words.classifier.when} then={words.classifier.under(root)} />
              </button>
            </div>
            <label className="flex items-center gap-2 text-[13px]">
              <Switch
                checked={settings.include_flow_tags}
                onCheckedChange={(include_flow_tags) => void updateSettings({ include_flow_tags })}
                data-testid="message-classification-flow-tags"
              />
              <Trans>Include Flowpad message tags</Trans>
            </label>
          </>
        )}
      </header>
      {error && rename === null && (
        <p role="alert" className="px-4 py-1 text-sm text-destructive">
          {error}
        </p>
      )}
      {(isError || bindings.isError) && (
        <button className="text-destructive" onClick={() => void (isError ? refetch() : bindings.refetch())}>
          <Trans>Couldn’t load tags. Try again</Trans>
        </button>
      )}
      <div className="stream-inbox-layout">
        {map ? (
          <div className="stream-inbox-map">
            <TagMap
              index={index}
              name={selected && index.tags.has(selected) ? selected : ''}
              type="flow_message"
              sort="name"
              open={(node) => open({ node: node || null })}
              openTag={(node) => open({ node })}
              streamInbox={{
                query,
                onQuery: setQuery,
                onEditing: setMapEditing,
                onSaved: (name) => {
                  void refresh();
                  if (name !== selected) open({ node: name });
                },
              }}
            />
          </div>
        ) : (
          <>
            <StreamInboxTagTree
              root={root}
              rows={rows}
              index={index}
              query={query}
              onQuery={setQuery}
              selected={selected}
              draft={edit}
              adding={adding}
              onSelect={(node) => open({ node })}
              onAdd={(name) => open({ adding: name })}
            >
              {adding && (
                <form
                  className="flex flex-wrap items-center gap-1.5 py-1"
                  style={{ marginInlineStart: 20 }}
                  onSubmit={(e) => {
                    e.preventDefault();
                    if (childName) addChild.mutate();
                  }}
                >
                  <input
                    autoFocus
                    value={child}
                    onChange={(e) => setChild(e.target.value)}
                    data-testid="stream-inbox-tag-child-name"
                    placeholder={t`Name`}
                    className="w-28 rounded border border-input bg-background px-2 py-1 text-xs"
                  />
                  <Button
                    type="submit"
                    size="sm"
                    disabled={!childName || addChild.isPending}
                    data-testid="stream-inbox-tag-child-save"
                  >
                    <Trans>Add</Trans>
                  </Button>
                  <Button type="button" size="sm" variant="ghost" onClick={() => open({ adding: null })}>
                    <Trans>Cancel</Trans>
                  </Button>
                  {childName && <span className="w-full text-xs text-muted-foreground">{childName}</span>}
                </form>
              )}
            </StreamInboxTagTree>
            <div className="stream-inbox-details">
              {isLoading && !row ? (
                <Loader2 className="animate-spin" />
              ) : selected ? (
                <>
                  <StreamInboxTagEditor
                    key={selected}
                    name={selected}
                    id={row?.id ?? undefined}
                    draft={draft}
                    onChange={(value) => {
                      setEdit(value);
                      setSaved(null);
                    }}
                    picking={iconOpen}
                    onPicking={setIconOpen}
                    editable={editable}
                    dirty={dirty}
                    saving={save.isPending}
                    saved={saved === selected}
                    onSave={() => save.mutate()}
                    onCancel={() => {
                      setEdit(null);
                      setError(null);
                    }}
                    menu={
                      <DropdownMenu>
                        <DropdownMenuTrigger
                          type="button"
                          aria-label={t`Tag actions`}
                          data-testid="stream-inbox-tag-actions"
                        >
                          <Ellipsis />
                        </DropdownMenuTrigger>
                        <DropdownMenuContent align="end">
                          <DropdownMenuItem
                            onSelect={() =>
                              navigation.openDock(
                                DockPointer.forTagGraph(selected, {
                                  carry: { ...tagReturnContext(options), origin_tag: selected },
                                }),
                              )
                            }
                          >
                            <Trans>Tag graph</Trans>
                          </DropdownMenuItem>
                          {row && (
                            <>
                              <DropdownMenuItem
                                disabled={dirty}
                                onSelect={() => {
                                  setError(null);
                                  setRename(selected);
                                }}
                              >
                                <Trans>Rename</Trans>
                              </DropdownMenuItem>
                              <DropdownMenuItem
                                data-testid={`stream-inbox-tag-delete-${selected}`}
                                onSelect={() => setDeleting(row)}
                              >
                                <Trans>Delete</Trans>
                              </DropdownMenuItem>
                            </>
                          )}
                        </DropdownMenuContent>
                      </DropdownMenu>
                    }
                  />
                  {row && (
                    <div className="stream-inbox-automations" data-testid="stream-inbox-tag-then">
                      <h2 className="flex items-center gap-2">
                        <Zap />
                        <Trans>Automations</Trans>
                      </h2>
                      {rules.length === 0 && (
                        <p className="mb-2 text-sm text-muted-foreground">
                          <Trans>No automations run when a message lands here.</Trans>
                        </p>
                      )}
                      <ul className="mb-2 space-y-1">
                        {rules.map(({ rule, from, inherited }) => (
                          <li key={rule.id}>
                            <button
                              type="button"
                              data-testid={`stream-inbox-tag-rule-${rule.id}`}
                              onClick={() => navigation.openDock(DockPointer.forAutomations({ trigger: rule.id }))}
                              className={cn(
                                'flex w-full items-center gap-2 rounded px-2 py-1 text-start text-sm hover:bg-muted',
                                !rule.enabled && 'opacity-60',
                              )}
                            >
                              <Zap className="size-3.5 shrink-0" />
                              <span className="truncate">{rule.name}</span>
                              {inherited && (
                                <span className="ms-auto shrink-0 text-xs text-muted-foreground">
                                  <Trans>from {from.split('.').at(-1)}</Trans>
                                </span>
                              )}
                            </button>
                          </li>
                        ))}
                      </ul>
                      <Button
                        type="button"
                        size="sm"
                        variant="outline"
                        data-testid="stream-inbox-tag-add-automation"
                        onClick={() =>
                          navigation.openDock(DockPointer.forAutomations({ creating: 'message', tag: selected }))
                        }
                      >
                        <Zap className="size-3.5" />
                        <Trans>Add automation</Trans>
                      </Button>
                    </div>
                  )}
                </>
              ) : (
                <p className="text-sm text-muted-foreground">
                  <Trans>Pick a tag to say when a message belongs there.</Trans>
                </p>
              )}
            </div>
          </>
        )}
        <TryPanel
          key={options.message}
          open={open}
          byName={byName}
          dirty={dirty}
          blocked={blocked || save.isPending}
          revision={revision}
        />
      </div>
      {rename !== null && (
        <Dialog
          open
          onOpenChange={(v) => {
            if (!v) {
              setRename(null);
              setError(null);
            }
          }}
        >
          <DialogContent>
            <DialogTitle>
              <Trans>Rename tag</Trans>
            </DialogTitle>
            <form
              className="grid gap-3"
              onSubmit={(e) => {
                e.preventDefault();
                if (!save.isPending) save.mutate();
              }}
            >
              <label className="text-sm">
                <Trans>Full name</Trans>
                <input
                  autoFocus
                  dir="ltr"
                  className="mt-1 w-full rounded border bg-background p-2"
                  data-testid="stream-inbox-tag-name"
                  value={rename}
                  onChange={(e) => setRename(e.target.value)}
                />
              </label>
              {error && (
                <p role="alert" className="text-destructive">
                  {error}
                </p>
              )}
              <div className="flex justify-end gap-2">
                <Button
                  type="button"
                  variant="ghost"
                  onClick={() => {
                    setRename(null);
                    setError(null);
                  }}
                >
                  <Trans>Cancel</Trans>
                </Button>
                <Button type="submit" disabled={!rename.trim() || rename.trim() === selected || save.isPending}>
                  <Trans>Rename</Trans>
                </Button>
              </div>
            </form>
          </DialogContent>
        </Dialog>
      )}
      <ConfirmDialog
        open={!!deleting}
        onOpenChange={(isOpen) => {
          if (!isOpen) setDeleting(null);
        }}
        testId="stream-inbox-tag-delete-confirm"
        variant="destructive"
        confirmLabel={t`Delete`}
        title={t`Delete tag`}
        description={t`Remove this tag's assignments and disable matching automations. Messages are kept.`}
        onConfirm={() => {
          void (async () => {
            if (!deleting) return;
            try {
              await Tag.remove(deleting.name!, { detach: true });
              setDeleting(null);
              await refresh(true);
              open({ node: null });
            } catch (e) {
              setError(errorMessage(e, t`Could not delete tag`));
            }
          })();
        }}
      />
    </section>
  );
}

// Each message owns its in-flight requests. Switching Tags / Map keeps this mounted.
function TryPanel({
  open,
  byName,
  blocked,
  dirty,
  revision,
}: {
  open: (patch: Record<string, string | null>) => void;
  byName: ReadonlyMap<string, Tag>;
  blocked: boolean;
  dirty: boolean;
  revision: number;
}) {
  const { t } = useLingui();
  const { currentDock, navigation } = useDockNavigation();
  const options = currentDock?.options ?? {};
  const [error, setError] = useState<string | null>(null);
  const messageId = options.message || null;
  const message = useEntity<FlowMessage>(messageId ? new TypeId(FlowMessage.type, messageId) : null).data;
  const [runs, setRuns] = useState<Array<{ answer: MessageClassification; revision: number }>>([]);
  const run = useMutation({
    mutationFn: async () => ({ answer: await message!.classify(), revision }),
    onSuccess: (result) => setRuns((previous) => [...previous.slice(-1), result]),
  });
  // `run=1` is a one-shot from a Classify button: it starts the run and leaves the URL by replacing its history
  // entry, so neither a reload nor Back runs it again.
  useEffect(() => {
    if (options.run !== '1' || !message || !currentDock) return;
    if (!blocked && !run.isPending) run.mutate();
    navigation.replaceDock(currentDock.withOption('run', null));
    // eslint-disable-next-line react-hooks/exhaustive-deps -- once per `run=1`, not per render
  }, [options.run, message?.id]);
  const result = runs.at(-1)?.answer;
  const landed = result?.exit_code === 0 ? result.value?.tag : undefined;
  const previous = runs.length > 1 ? runs[0].answer.value?.tag : undefined;
  // The classifier answered "none of these" (an empty tag) — not an answer it could not give.
  const noTagFits = result?.exit_code === 0 && result.value?.tag === '';
  const percent = typeof result?.value?.confidence === 'number' ? Math.round(result.value.confidence * 100) : null;
  const sure = percent !== null && (
    <span className="text-xs text-muted-foreground" data-testid="stream-inbox-tag-try-sure">
      <Trans>{percent}% sure</Trans>
    </span>
  );
  const stale = !!result && (dirty || runs.at(-1)?.revision !== revision);
  const picking = options.pick === '1' || !messageId;
  const { data: recent = [] } = useEntitiesQuery<FlowMessage>(recentMessagesQuery, { enabled: picking });
  const [search, setSearch] = useState('');
  // Ticked in the picker: Classify opens the dry-run table for them.
  const [ticked, setTicked] = useState<string[]>([]);
  const classifying = useClassifyRun();

  const [sender, subject] = messageLabel(message);
  const current = message?.tags ?? [];

  const target = landed ? byName.get(landed) : undefined;
  return (
    <aside className="stream-inbox-try" data-testid="stream-inbox-tag-try">
      <h2 className="flex items-center justify-between">
        {picking ? <Trans>Pick a message</Trans> : <Trans>Try</Trans>}
        {!picking && (
          <button type="button" data-testid="stream-inbox-tag-try-another" onClick={() => open({ pick: '1' })}>
            <Trans>Select message</Trans>
            <ChevronDown />
          </button>
        )}
      </h2>
      {error && (
        <p role="alert" className="text-destructive">
          {error}
        </p>
      )}
      {picking ? (
        <>
          <input
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            placeholder={t`Search messages`}
            className="mb-2 block w-full rounded border border-input bg-background p-2 text-xs"
          />
          <ul className="max-h-80 overflow-auto">
            {recent
              .filter(
                (m) => m.id && !m.is_draft && messageLabel(m).join(' ').toLowerCase().includes(search.toLowerCase()),
              )
              .slice(0, 20)
              .map((m) => {
                const [who, what] = messageLabel(m);
                return (
                  <li key={m.id} className="flex items-center gap-2 px-1">
                    <Checkbox
                      checked={ticked.includes(m.id)}
                      onCheckedChange={() =>
                        setTicked((all) => (all.includes(m.id) ? all.filter((id) => id !== m.id) : [...all, m.id]))
                      }
                      aria-label={t`Select conversation`}
                      data-testid={`stream-inbox-tag-try-tick-${m.id}`}
                      className="h-3.5 w-3.5 border-muted-foreground"
                    />
                    <button
                      type="button"
                      data-testid={`stream-inbox-tag-try-pick-${m.id}`}
                      onClick={() => open({ message: m.id, conversation: m.conversation_id ?? null, pick: null })}
                      className="min-w-0 flex-1 truncate rounded px-2 py-1.5 text-start text-xs hover:bg-muted"
                    >
                      <b>{who}</b> — {what}
                    </button>
                  </li>
                );
              })}
          </ul>
          {ticked.length > 0 && (
            <div className="mt-2 flex items-center justify-between border-t border-border pt-2">
              <span className="text-xs text-muted-foreground">
                <Trans>{ticked.length} selected</Trans>
              </span>
              <Button
                size="sm"
                // One message runs right here in the Try pane; several get the dry-run table.
                onClick={() => {
                  if (ticked.length > 1) {
                    const conversations = ticked.map((id) => recent.find((m) => m.id === id)?.conversation_id);
                    setTicked([]);
                    return classifying.start(conversations.filter((id): id is string => !!id));
                  }
                  const conversation = recent.find((m) => m.id === ticked[0])?.conversation_id ?? null;
                  setTicked([]);
                  open({ message: ticked[0], conversation, pick: null, run: '1' });
                }}
                data-testid="stream-inbox-tag-try-classify"
                disabled={blocked}
              >
                <Tags className="size-3.5" />
                <Trans>Classify</Trans>
              </Button>
            </div>
          )}
        </>
      ) : (
        <>
          <div className="stream-inbox-sample" data-testid="stream-inbox-tag-try-message">
            {/* The message in full, as the Stream Inbox opens it — in a wide popup, so the editor stays put. */}
            <button
              type="button"
              className="block w-full text-start hover:opacity-80"
              disabled={!message?.conversation_id}
              onClick={() => open({ reading: '1' })}
              data-testid="stream-inbox-tag-try-open-message"
            >
              <span className="text-xs text-muted-foreground">{sender}</span>
              <strong>{subject}</strong>
              {message?.envelope?.subject && message.text && (
                <span className="line-clamp-4 text-muted-foreground">{message.text}</span>
              )}
            </button>
          </div>
          <div className="mt-3 flex items-center gap-2">
            <Button
              size="sm"
              disabled={blocked || !message || run.isPending}
              onClick={() => run.mutate()}
              data-testid="stream-inbox-tag-try-run"
            >
              {run.isPending ? <Loader2 className="animate-spin" /> : result ? <RotateCw /> : <Play />}{' '}
              {result ? <Trans>Rerun</Trans> : <Trans>Run</Trans>}
            </Button>
            {run.isPending && (
              <span role="status" className="text-xs text-muted-foreground" data-testid="stream-inbox-tag-try-running">
                <Trans>Classifying…</Trans>
              </span>
            )}
          </div>
          {run.isError && (
            <p role="alert" className="mt-2 text-xs text-destructive">
              {errorMessage(run.error, t`Could not classify`)}
            </p>
          )}
          {result && (
            <div className={cn('stream-inbox-result', stale && 'opacity-50')} data-testid="stream-inbox-tag-try-result">
              {landed ? (
                <>
                  <div className="text-xs text-muted-foreground">
                    {stale ? <Trans>Lands on (stale — instructions changed)</Trans> : <Trans>Lands on</Trans>}
                  </div>
                  <div className="mt-1 flex items-center gap-2">
                    {/* The answer where the run was started: its tag opens in the editor beside it. */}
                    <button
                      type="button"
                      title={t`Open this tag`}
                      data-testid="stream-inbox-tag-try-landed"
                      onClick={() => open({ node: landed })}
                    >
                      <span className="stream-inbox-match" title={landed}>
                        <TagMark tag={{ color: target?.color ?? null, iconKey: target?.icon_key ?? null }} />
                        {target?.title || landed.split('.').at(-1)}
                      </span>
                    </button>
                    {sure}
                  </div>
                  {result.detail && result.detail !== `Lands on ${landed}.` && (
                    <p className="text-muted-foreground">{result.detail}</p>
                  )}
                  {previous && previous !== landed && (
                    <div className="text-xs text-muted-foreground line-through" data-testid="stream-inbox-tag-try-was">
                      <Trans>was {previous}</Trans>
                    </div>
                  )}
                </>
              ) : (
                <>
                  <p
                    className="flex items-center gap-2 text-xs text-muted-foreground"
                    data-testid="stream-inbox-tag-try-unavailable"
                    data-reason={result.unavailable ?? ''}
                  >
                    {result.detail}
                    {noTagFits && sure}
                  </p>
                  {/* No tag fits: the classifier skill reads the conversation and proposes one. Its answer is a
                          message in the classifier's conversation, so nobody waits here. */}
                  {noTagFits && message?.conversation_id && (
                    <Button
                      size="sm"
                      variant="outline"
                      className="mt-2"
                      data-testid="stream-inbox-tag-try-suggest"
                      onClick={() => classifying.start([message.conversation_id!])}
                    >
                      <Tags className="size-3.5" />
                      <Trans>Suggest a new tag</Trans>
                    </Button>
                  )}
                </>
              )}
              <div
                className="mt-2 flex flex-wrap items-center gap-1 text-xs text-muted-foreground"
                data-testid="stream-inbox-tag-try-current"
              >
                <Trans>Current</Trans>
                {current.length ? (
                  current.map((tag) => <TagChip key={tag} name={tag} color={byName.get(tag)?.color} />)
                ) : (
                  <TagOffIcon className="size-3 text-foreground" aria-label={t`No tags`} />
                )}
              </div>
              {landed && !current.includes(landed) && (
                <Button
                  size="sm"
                  variant="outline"
                  className="mt-2"
                  data-testid="stream-inbox-tag-try-apply"
                  onClick={() =>
                    void message!
                      .applyClassification(landed)
                      .catch((e) => setError(errorMessage(e, t`Could not change tags`)))
                  }
                >
                  <Trans>Apply to message</Trans>
                </Button>
              )}
            </div>
          )}
        </>
      )}
      {!picking && result?.run && (
        // The whole decision as it happened — the message it read, the tags it chose from, the answer.
        <details
          className={cn('mt-4 overflow-auto rounded-md border border-border p-3', stale && 'opacity-50')}
          data-testid="stream-inbox-tag-try-data"
        >
          <summary className="cursor-pointer">
            <Trans>Decision details</Trans>
          </summary>
          <KindValue kind="decision.run" value={result.run} testId="stream-inbox-tag-try-run-data" />
        </details>
      )}
      {options.reading === '1' && message?.conversation_id && (
        <Dialog open onOpenChange={(isOpen) => !isOpen && open({ reading: null })}>
          <DialogContent className="flex h-[85vh] max-w-6xl flex-col p-0" data-testid="stream-inbox-tag-try-reading">
            <DialogTitle className="sr-only">{subject}</DialogTitle>
            <ConversationPanel
              conversationId={message.conversation_id}
              selectedMessageId={message.id}
              className="min-h-0 flex-1"
            />
          </DialogContent>
        </Dialog>
      )}
      {classifying.callId && <ClassifyDialog callId={classifying.callId} onClose={classifying.close} />}
    </aside>
  );
}
