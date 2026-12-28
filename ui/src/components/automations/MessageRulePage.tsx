/**
 * A rule on messages arriving — an IF, a list of steps, a fast test, Save (docs/snippets/stream-inbox-automations.md).
 *
 *   IF a message is tagged [billing] on [Work mail]
 *   and only if [ it asks for a refund or disputes a charge ]
 *   THEN 1 Run an agent [Billing helper] [ draft the reply … ]  2 Mark as read  …
 *
 * The tags and the sentence are the rule's `if` (the backend words the sentence into the gate's question);
 * the steps are its `then` (`ThenStepsEditor`). Enabled is a toggle at the top; Save only saves. Under the
 * sentence, a fast test asks the gate about any text; on the right, the try list asks it about
 * recent real messages. Every call goes through the hooks layer → `Trigger.*`.
 * Beside a Vibe chat the two work on the same form (`useChatBeside`): the chat reads it, fills it in and saves it, as the
 * person can. On its own, the page has the Vibe button that opens it beside one.
 */
import { Trans, useLingui } from '@lingui/react/macro';
import { FlowMessage, Trigger, TypeId, messageRuleFields, parseTarget, stepsOfThen, swapTag, tagIsWithin, type AutomationForm, type AutomationProposal, type DataSource, type ITrigger, type ReportTo, type RuleStep, type TryRow } from '@sdk';
import { AlertTriangle, ArrowLeft, Check, ChevronDown, ExternalLink, Loader2, Play, Plus, Save, Trash2, Zap } from 'lucide-react';
import { type ReactNode, useEffect, useMemo, useRef, useState } from 'react';
import { Button } from '@src/components/ui/button';
import { ConfirmDialog } from '@src/components/ui/confirm-dialog';
import { Checkbox } from '@src/components/ui/checkbox';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { Switch } from '@src/components/ui/switch';
import { Textarea } from '@src/components/ui/textarea';
import {
  useAutomation,
  useAutomationCheck,
  useAutomationTrigger,
  useDecideOn,
  useDecideOnRecent,
  useDeleteAutomation,
  useExistingCount,
  useRunOnExisting,
  useRunOnce,
  useRunnableAgents,
  useSaveAutomation,
  useSetAutomationEnabled,
} from '@src/hooks/automations/useAutomations';
import { sourcesQuery } from '@src/components/data-sources/use-source-specs';
import { useEntitiesQuery, useEntity } from '@src/hooks/entity-hooks';
import { useContext } from '@src/hooks/useContext';
import { useAttachedChannels } from '@src/components/stream-inbox-view/AttachedChannelsBar';
import { channelsOwnerFor } from '@src/components/stream-inbox-view/channel-owner';
import { isListening } from '@src/components/data-sources/source-attention';
import { errorMessage } from '@src/lib/error-message';
import { cn } from '@src/lib/utils';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { ViewType } from '@src/types/ViewType';
import { notify } from '@src/notifications';
import { messageRecipeById } from './automation-recipes';
import { pillClass } from './Pills';
import type { AutomationsRoute } from './automations-pointer';
import { TagField } from '@src/components/tags/quick/TagField';
import { ThenSteps } from './ThenSteps';
import { ThenStepsEditor, missingInSteps, useStepKindWords } from './ThenStepsEditor';
import { EntityChip } from '@src/components/conversation/EntityChip';
import { useTagDefinitions } from '@src/components/tags/MessageTags';
import { tagChipStyle } from '@src/components/tags/tag-chip';
import { messageTagReturn } from '@src/components/tags/message-tag-navigation';
import { automateMessageTask } from '@src/components/conversation/AutomateMessage';
import { VibeButton } from '@src/components/vibe-button/VibeButton';
import type { VibeTask } from '@src/components/vibe-button/open-vibe-task';
import { useChatBeside, useTellChat } from '@src/hooks/use-chat-beside';
import { deepEqual } from '@sdk/utils/deep-equal';
import { rebase } from './automation-draft';

interface Draft {
  /** null = named after what it catches and does. */
  name: string | null;
  message_tags: string[];
  enabled: boolean;
  catch: string;
  /** Data source ids. Empty = any channel. */
  sources: string[];
  /** The Then, in order. Empty on a rule whose `then` this screen does not edit. */
  steps: RuleStep[];
  /** The run's answer goes into the message's conversation, for this person only (else: Automations). */
  report_to: ReportTo;
}

function draftOf(t: ITrigger): Draft {
  return {
    name: t.name ?? null,
    message_tags: t.message_tags ?? [],
    enabled: t.enabled ?? true,
    catch: t.gate?.sentence ?? '',
    sources: (t.tag_scope ?? []).map((s) => parseTarget(s)[1] ?? s),
    steps: stepsOfThen(t.then),
    report_to: t.report_to ?? 'conversation',
  };
}

/** The form's fields by the names the chat uses. */
const FORM_FIELDS: Record<keyof AutomationForm, keyof Draft> = {
  name: 'name', message_tags: 'message_tags', condition: 'catch', channels: 'sources', then: 'steps', report_to: 'report_to',
};
const formFields = (form: object) => Object.keys(form) as (keyof AutomationForm)[];

/** What the chat proposed, as this form's own fields: only the ones it named. */
function patchOf(form: AutomationForm): Partial<Draft> {
  const read = draftOf({ ...form, gate: { sentence: form.condition }, tag_scope: form.channels } as ITrigger);
  return Object.fromEntries(formFields(form).map((field) => [FORM_FIELDS[field], read[FORM_FIELDS[field]]]));
}

/** The fields the chat put forward for `automation` after version `took`; null when there is nothing new. */
function newProposal(proposal: AutomationProposal | undefined, automation: string | null, took: number): AutomationForm | null {
  if ((proposal?.automation ?? null) !== automation) return null;
  const fresh = Object.entries(proposal?.form ?? {}).filter(([field]) => (proposal?.at?.[field as keyof AutomationForm] ?? 0) > took);
  return fresh.length ? (Object.fromEntries(fresh) as AutomationForm) : null;
}

export function MessageRulePage({ route }: { route: AutomationsRoute }) {
  const { t } = useLingui();
  const { navigation, currentDock } = useDockNavigation();
  const sourceMessage = useEntity<FlowMessage>(route.message ? new TypeId(FlowMessage.type, route.message) : null).data;
  const tagDefinitions = useTagDefinitions();
  const tagColors = useMemo(() => new Map(tagDefinitions.map((tag) => [tag.name ?? '', tag.color])), [tagDefinitions]);
  const stepWords = useStepKindWords();
  const returnContext = {
    message: route.message ?? '',
    conversation: route.conversation ?? sourceMessage?.conversation_id ?? '',
    ...(route.back ? { back: route.back } : {}),
  };
  const returnPointer = messageTagReturn(returnContext, 'picker');
  const triggerId = route.trigger ?? null;
  const isNew = !triggerId;
  // The row is the rule. The list is read once, for the one thing only it knows (whether Flowpad owns the
  // rule) — this page holds no poll of every automation.
  const { automation } = useAutomation(triggerId, { poll: false });
  const triggerQuery = useAutomationTrigger(triggerId);
  const save = useSaveAutomation();
  // Lock an isNew form from save start until the saved rule's route replaces it: the address changes first,
  // and clicking Try or Save before the page does cannot create a duplicate rule.
  const createLockedRef = useRef(false);
  const createdIdRef = useRef<string | null>(null);
  const saveLocked = save.isPending || (isNew && save.isSuccess);
  const remove = useDeleteAutomation();
  const setEnabled = useSetAutomationEnabled();
  const decide = useDecideOn();
  const tries = useDecideOnRecent(triggerId, 20);
  const runOnce = useRunOnce();
  const check = useAutomationCheck();
  const agents = useRunnableAgents();
  const { data: sources = [] } = useEntitiesQuery<DataSource>(sourcesQuery);
  // The channels offered are the ones listening in the user's Stream Inbox, plus any the rule already names.
  const { localUser } = useContext();
  const streamInboxOwner = useMemo(() => channelsOwnerFor(undefined, localUser?.id), [localUser?.id]);
  const { rows: streamInboxChannels } = useAttachedChannels(streamInboxOwner);

  /** The Vibe chat this page is beside: it is told the form, fills it in, and can do whatever the page can. */
  const chat = useChatBeside();
  /** Where Save goes back to. Beside a chat it stays. */
  const saveReturnsTo = chat ? null : returnPointer;
  const loadKey = isNew
    ? `new:${route.recipe ?? ''}:${route.source ?? ''}:${route.tag ?? ''}:${route.message ?? ''}`
    : `id:${triggerId}`;
  // `took`: the version of the chat's last proposal that is in this draft.
  const [loaded, setLoaded] = useState<{ key: string; base: Draft; draft: Draft; took: number } | null>(null);
  useEffect(() => {
    if (loaded?.key === loadKey) return;
    let base: Draft | null = null;
    if (isNew) {
      const recipe = messageRecipeById(route.recipe);
      base = {
        name: null,
        // Started from a tag ("automate this tag"): the tag is already chosen.
        message_tags: route.tag ? [route.tag] : [],
        enabled: true,
        report_to: 'conversation',
        catch: recipe?.catch ?? '',
        sources: route.source ? [route.source] : [],
        // From a tag the job is usually one plain step (Mark as read): start empty, not with an example agent.
        steps: route.tag ? [] : [{ kind: 'run_agent', agent: '', prompt: recipe?.prompt ?? '' }],
      };
    } else if (triggerQuery.data) base = draftOf(triggerQuery.data as ITrigger);
    if (base) setLoaded({ key: loadKey, base, draft: base, took: 0 });
  }, [loadKey, loaded?.key, isNew, route.recipe, route.source, route.tag, triggerQuery.data]);

  const readOnly = !!automation?.read_only;
  // What the chat proposes goes into the draft as it arrives: the fields it names, and nothing is saved.
  const proposal = chat?.context_data?.automation_form as AutomationProposal | undefined;
  useEffect(() => {
    if (!loaded || loaded.key !== loadKey) return;
    const proposed = newProposal(proposal, triggerId, loaded.took);
    if (!proposed) return;
    setLoaded({ ...loaded, draft: { ...loaded.draft, ...patchOf(proposed) }, took: proposal?.version ?? 0 });
  }, [proposal, loaded, loadKey, triggerId]);
  // Saved, or switched, from the chat or another window: what the person is not changing follows.
  const read = triggerQuery.data;
  useEffect(() => {
    if (read) setLoaded((l) => (l?.key === `id:${read.id}` ? rebase(l, draftOf(read as ITrigger)) : l));
  }, [read]);

  // Saved rules: Check once, so a missing Decision API is said in one banner.
  useEffect(() => {
    if (triggerId) check.mutate({ triggerId });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [triggerId]);

  const [sample, setSample] = useState('');
  const [conditionOpen, setConditionOpen] = useState(false);
  // The count the dialog was opened with: it stays while the run empties the live count.
  const [confirmExisting, setConfirmExisting] = useState<number | null>(null);
  const runExisting = useRunOnExisting();
  const [confirmDelete, setConfirmDelete] = useState(false);
  const draft = loaded?.draft ?? null;
  const setDraft = (patch: Partial<Draft>) => setLoaded((l) => (l ? { ...l, draft: { ...l.draft, ...patch } } : l));
  const setTags = (message_tags: string[]) => setDraft({ message_tags });
  // The default name's right-hand side: the first agent, else what the first step does.
  const firstAgent = draft?.steps.find((s) => s.kind === 'run_agent')?.agent;
  const agentName =
    (agents.data ?? []).find((a) => `agent-${a.id}` === firstAgent)?.name ?? (draft?.steps[0] ? stepWords[draft.steps[0].kind].name : '');
  // Steps nothing can read: said above the step list until they are chosen again.
  const thenProblem = automation?.then?.find((part) => part.kind === 'nothing')?.problem ?? null;
  // A `then` the builder does not write (a callback, a Wizard, older actions) stays on this trigger unchanged,
  // until the draft has steps of its own.
  const preserveThen =
    !isNew && !!triggerQuery.data && !thenProblem && !stepsOfThen(triggerQuery.data.then).length && !draft?.steps.length;
  // The row shape is the SDK's (`messageRuleFields`): the screen's Save and `Trigger.onMessage` make the same row.
  const fields = draft
    ? messageRuleFields(draft, agentName)
    : null;
  if (fields && preserveThen) {
    fields.then = triggerQuery.data?.then;
    fields.actions = triggerQuery.data?.actions;
    fields.action = triggerQuery.data?.action;
  }
  const dirty = !!loaded && !deepEqual(loaded.draft, loaded.base);
  const missing = draft ? [!draft.catch.trim() && !draft.message_tags.length && 'catch', ...(preserveThen ? [] : missingInSteps(draft.steps))].filter(Boolean) : [];
  const byTags = !!draft?.message_tags.length;
  // A tag rule needs no sentence: the condition, its fast test and the Try list wait behind "+ Condition".
  const showCondition = !byTags || !!draft?.catch.trim() || conditionOpen;
  const tagWords = (draft?.message_tags ?? []).map((tag) => tag.split('.').at(-1)).join(', ');
  // A rule that only marks read, or only archives, says so; any other says how many it queued. Marking read on the
  // way to the archive is still archiving, as the count has it (`existing_targets`).
  const onlyDoes = (...kinds: RuleStep['kind'][]) => !!draft?.steps.length && draft.steps.every((step) => kinds.includes(step.kind));
  const onlyMarkRead = onlyDoes('mark_read');
  const onlyArchive = !onlyMarkRead && onlyDoes('archive', 'mark_read');
  const hasAgent = !!draft?.steps.some((s) => s.kind === 'run_agent');
  // A saved tag rule acts on messages tagged from now on; "Run on existing" runs it on the ones already tagged.
  const existing = useExistingCount(triggerId, byTags && !dirty && !!draft?.enabled && !readOnly && runExisting.data === undefined);
  // Check's findings on the `if`: no decider at all is the banner (nothing can be asked); anything else wrong
  // with the sentence is said under it.
  const failing = (check.data?.findings ?? []).filter((f) => !f.ok);
  const noDecisionApi = failing.find((f) => f.area === 'decider')?.message ?? null;
  const ifProblem = failing.find((f) => f.area === 'if')?.message ?? null;

  // What the chat is told: this form, unsaved edits included. The skill's script reads these names.
  const edited = formFields(FORM_FIELDS).filter((field) => !deepEqual(loaded?.draft[FORM_FIELDS[field]], loaded?.base[FORM_FIELDS[field]]));
  const form = draft && fields && {
    name: fields.name, message_tags: draft.message_tags, condition: draft.catch.trim(), channels: fields.tag_scope,
    then: fields.then ?? null, report_to: draft.report_to,
  };
  useTellChat(chat, form && {
    automation: triggerId ? { id: triggerId, name: triggerQuery.data?.name ?? '' } : null,
    on: draft.enabled,
    form,
    unsaved: edited,
    missing: missing.map(String),
    message: route.message ?? null,
    last_test: decide.data ? { would_catch: !!decide.data.met, why: decide.data.unavailable ?? decide.data.reason ?? null } : null,
    took: loaded?.took ?? 0,
  });

  if (!draft || !fields) {
    return (
      <div className="p-6 text-sm text-muted-foreground" data-testid="message-rule-loading">
        {triggerQuery.error ? errorMessage(triggerQuery.error, t`Could not load this rule`) : <Trans>Loading…</Trans>}
      </div>
    );
  }

  const doSave = async (returnAfterSave = false): Promise<string | null> => {
    if (isNew && createLockedRef.current) return createdIdRef.current;
    if (returnAfterSave && saveReturnsTo && !dirty && !isNew) { navigation.openDock(saveReturnsTo); return triggerId; }
    if (missing.length) {
      notify.error({
        title: t`Not ready to save`,
        message: [
          missing.includes('catch') && t`Say what to catch.`,
          missing.includes('steps') && t`Add a step.`,
          missing.includes('agent') && t`Pick who handles it.`,
          missing.includes('prompt') && t`Say what they should do.`,
          missing.includes('script') && t`Say which command to run.`,
        ]
          .filter(Boolean)
          .join(' '),
        forceToast: true,
      });
      return null;
    }
    if (isNew) createLockedRef.current = true;
    try {
      const saved = await save.mutateAsync({ triggerId, fields });
      if (isNew && saved.id) createdIdRef.current = saved.id;
      setLoaded((l) => (l ? { ...l, base: l.draft } : l));
      // The automation is saved whatever becomes of its chat.
      if (chat && saved.id)
        await Trigger.linkChat(saved.id, chat.id).catch((e) => console.error('[MessageRulePage] could not link the chat', e));
      if (isNew && saved.id) navigation.openDock(DockPointer.forAutomations({ trigger: saved.id, ...returnContext }));
      notify.success({ title: isNew ? t`Rule created` : t`Saved`, message: fields.name });
      if (returnAfterSave && saveReturnsTo) navigation.openDock(saveReturnsTo);
      return saved.id ?? triggerId;
    } catch (e) {
      if (isNew && !createdIdRef.current) createLockedRef.current = false;
      notify.error({ title: t`Could not save`, message: errorMessage(e, t`Save failed`), forceToast: true });
      return null;
    }
  };

  // This page beside a chat about it, with the edits made so far.
  const vibeTask: VibeTask = {
    ...(isNew && sourceMessage
      ? automateMessageTask(sourceMessage, currentDock)
      : {
          about: triggerId ? [new TypeId(Trigger.type, triggerId)] : [],
          task: 'Use the auto-stream-inbox skill on the message automation open beside the chat: explain it, find out what is wrong with it, or change it.',
          ask: triggerId ? t`Ask about this automation, or say what to change` : t`What should happen with messages like this?`,
          chatKey: triggerId ? `automation:${triggerId}` : undefined,
          start: () => ({ name: triggerQuery.data?.name || t`New automation` }),
        }),
    title: t`Open in Vibe`,
    beside: DockPointer.forAutomations(route),
    onReady: async (process) => {
      if (edited.length && form) await Trigger.propose(process.id, triggerId, Object.fromEntries(edited.map((field) => [field, form[field]])));
    },
  };

  const onToggle = (on: boolean) => {
    if (isNew) return setDraft({ enabled: on });
    setEnabled.mutate(
      { triggerId, enabled: on },
      {
        onSuccess: () =>
          setLoaded((l) => (l ? { ...l, base: { ...l.base, enabled: on }, draft: { ...l.draft, enabled: on } } : l)),
        onError: (e) => notify.error({ title: t`Could not change it`, message: errorMessage(e, t`It did not work`), forceToast: true }),
      },
    );
  };

  const doFastTest = () => {
    // The sentence as typed is what is tested: the builder's fields when new or edited, the row when saved.
    const about = sample.trim() ? { text: sample.trim() } : { messageId: route.message ?? undefined };
    decide.mutate(triggerId && !dirty ? { triggerId, ...about } : { spec: fields, ...about });
    if (currentDock) navigation.openDock(currentDock.withOption('preview', '1'));
  };

  const doTry = async () => {
    // The try list asks the saved rule: an unsaved or edited one is saved first (which opens its page).
    if (isNew && createLockedRef.current) return;
    if (triggerId && !dirty) return void tries.refetch();
    await doSave();
  };

  const verdict = currentDock?.options?.preview === '1' ? decide.data : undefined;
  const tagLinks = (names: string[]) => <div className="flex flex-wrap gap-1" data-testid="message-rule-tag-links">{names.map((name) => {
    const tag = tagDefinitions.find((definition) => definition.name === name);
    return <EntityChip key={name}
      entity={{ type: 'tag', id: tag?.id, name: name.split('.').at(-1) }}
      title={name} style={tagChipStyle(tag?.color)}
      onClick={() => navigation.openDock(DockPointer.forTagGraph(name, { carry: { ...returnContext, origin_tag: name } }))} />;
  })}</div>;
  const caughtWord = (row: TryRow['verdict']) => {
    const sure = Math.round((row.confidence ?? 0) * 100);
    if (row.unavailable) return { kind: 'no', text: t`Couldn’t ask`, sure };
    if (row.met) return { kind: 'yes', text: t`Would catch`, sure };
    return sure >= 50 ? { kind: 'unsure', text: t`Not sure, so no`, sure } : { kind: 'no', text: t`Would not`, sure };
  };

  const streamInboxIds = new Set(streamInboxChannels.map((s) => s.id));
  const channels = [
    ...streamInboxChannels.filter((s) => isListening(s) || draft.sources.includes(s.id)),
    ...sources.filter((s) => draft.sources.includes(s.id) && !streamInboxIds.has(s.id)),
  ];
  const channelName = (id: string) => {
    const found = sources.find((s) => s.id === id);
    return found?.name || found?.channel || id;
  };
  const channelOption = (id: string, checked: boolean, onChange: () => void, label: ReactNode) => (
    <label key={id} className="flex cursor-pointer items-center gap-2 rounded px-2 py-1.5 text-sm hover:bg-muted">
      <Checkbox checked={checked} onCheckedChange={onChange} data-testid={`message-rule-source-${id}`} />
      <span className="min-w-0 truncate">{label}</span>
    </label>
  );
  const toggleSource = (id: string) =>
    setDraft({ sources: draft.sources.includes(id) ? draft.sources.filter((s) => s !== id) : [...draft.sources, id] });

  return (
    <div className="flex h-full min-h-0 flex-col" data-testid="message-rule-page" data-automation-id={triggerId ?? 'new'}>
      <header className="flex flex-col gap-2 border-b border-border px-6 pb-3 pt-4">
        <div className="flex items-center gap-3">
          <button
            type="button"
            onClick={() => navigation.openDock(DockPointer.forAutomations())}
            className="flex w-fit items-center gap-1 text-xs text-muted-foreground hover:text-foreground"
            data-testid="automation-back"
          >
            <ArrowLeft className="size-3.5" aria-hidden />
            <Trans>Automations</Trans>
          </button>
          {returnPointer && <button type="button" data-testid="message-rule-back" className="text-xs underline" onClick={() => navigation.openDock(returnPointer, undefined, { topLevel: true })}><Trans>Back to message</Trans></button>}
          <span className="flex-1" />
          {!chat && !readOnly && (
            <VibeButton {...vibeTask} showTitle testId="automation-vibe" className="border border-violet-500/40 px-2 py-1 text-xs" />
          )}
          <label className="flex items-center gap-2 text-sm">
            <Switch
              checked={draft.enabled}
              onCheckedChange={onToggle}
              disabled={readOnly || setEnabled.isPending}
              aria-label={draft.enabled ? t`Turn off` : t`Turn on`}
              data-testid="message-rule-enabled"
            />
            <Trans>Enabled</Trans>
          </label>
          {!isNew && !readOnly && (
            <Button variant="ghost" size="icon" onClick={() => setConfirmDelete(true)} aria-label={t`Delete`} data-testid="automation-delete">
              <Trash2 className="size-4" aria-hidden />
            </Button>
          )}
        </div>
        {noDecisionApi && (
          <div
            className="flex items-center gap-3 rounded-md border border-amber-500/50 bg-amber-500/10 px-3 py-2 text-sm"
            data-testid="message-rule-no-decision-api"
          >
            <AlertTriangle className="size-4 shrink-0" aria-hidden />
            <span className="min-w-0 flex-1">{noDecisionApi}</span>
            <Button variant="outline" size="sm" className="gap-1" onClick={() => navigation.openTab(ViewType.LLM_SOURCES)}>
              <Trans>Token sources</Trans>
              <ExternalLink className="size-3.5" aria-hidden />
            </Button>
          </div>
        )}
      </header>

      <div className="min-h-0 flex-1 overflow-auto">
        <div className="grid gap-5 px-6 py-5 lg:grid-cols-[minmax(0,5fr)_minmax(18rem,4fr)]">
          <div className="flex min-w-0 flex-col gap-6">
            {/* Catch */}
            <section className="flex flex-col gap-2" data-testid="message-rule-catch">
              <div className="flex flex-wrap items-center gap-2 text-sm">
                <span className="text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
                  <Trans>If</Trans>
                </span>
                <span className="text-muted-foreground">
                  <Trans>a message is tagged</Trans>
                </span>
                <span data-testid="message-rule-tags" className="min-w-[8rem] rounded-md border border-border px-1.5 py-0.5" title={t`Includes the tags under it. Runs once per message.`}>
                  <TagField
                    tags={draft.message_tags}
                    readOnly={readOnly}
                    onAdd={(tag) => setTags([...draft.message_tags, tag])}
                    onReplace={(old, next) => setTags(swapTag(draft.message_tags, old, next))}
                    onRenamed={(was, now) =>
                      // The ones under it moved along. A saved rule was changed with everything else; this is the form.
                      setTags(draft.message_tags.map((tag) => (tagIsWithin(tag, was) ? now + tag.slice(was.length) : tag)))
                    }
                    onRemove={(tag) => setTags(draft.message_tags.filter((value) => value !== tag))}
                  />
                </span>
                <span className="text-muted-foreground">
                  <Trans>on</Trans>
                </span>
                <Popover>
                  <PopoverTrigger asChild>
                    <button
                      type="button"
                      disabled={readOnly}
                      className={cn(pillClass(draft.sources.length > 0), 'inline-flex items-center gap-1')}
                      data-testid="message-rule-sources"
                      data-sources={draft.sources.join(',')}
                    >
                      {draft.sources.length === 0 ? (
                        <Trans>Any channel</Trans>
                      ) : draft.sources.length === 1 ? (
                        channelName(draft.sources[0])
                      ) : (
                        <Trans>Selected channels · {draft.sources.length}</Trans>
                      )}
                      <ChevronDown className="size-3" />
                    </button>
                  </PopoverTrigger>
                  <PopoverContent align="start" className="max-h-72 w-64 overflow-auto p-1" role="group" aria-label={t`Channels`}>
                    {channelOption('any', draft.sources.length === 0, () => setDraft({ sources: [] }), <Trans>Any channel</Trans>)}
                    {channels.map((s) => channelOption(s.id, draft.sources.includes(s.id), () => toggleSource(s.id), channelName(s.id)))}
                  </PopoverContent>
                </Popover>
              </div>
              {showCondition ? <>
              <div className="flex items-baseline gap-2 text-sm">
                <span className="text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
                  <Trans>and only if</Trans>
                </span>
                <span className="text-xs text-muted-foreground">
                  <Trans>optional</Trans>
                </span>
              </div>
              <Textarea
                value={draft.catch}
                onChange={(e) => setDraft({ catch: e.target.value })}
                disabled={readOnly}
                rows={2}
                placeholder={t`it asks for a refund or disputes a charge`}
                className="text-sm"
                data-testid="message-rule-catch-text"
              />
              {!!sourceMessage?.tags?.length && <div data-testid="message-rule-origin-tags" className="space-y-1">
                <p className="text-xs text-muted-foreground"><Trans>Tags on this message</Trans></p>
                {tagLinks(sourceMessage.tags)}
              </div>}
              {ifProblem && (
                <p className="rounded-md border border-amber-500/50 bg-amber-500/10 px-2 py-1 text-xs" data-testid="message-rule-if-problem">
                  {ifProblem}
                </p>
              )}
              <p className="text-xs text-muted-foreground">
                <Trans>
                  Say it the way you’d tell a colleague. Each new message is read and decided on. Your own and your
                  agents’ messages are never caught.
                </Trans>
              </p>
              {/* Fast test */}
              <div className="grid grid-cols-[minmax(0,1fr)_auto] gap-2 rounded-md border border-dashed border-border bg-muted/30 p-2" data-testid="message-rule-fast-test">
                <Textarea
                  value={sample}
                  onChange={(e) => setSample(e.target.value)}
                  rows={2}
                  placeholder={route.message ? t`The message you came from — or paste any message` : t`Paste or type any message`}
                  className="text-sm"
                  data-testid="message-rule-sample"
                />
                <div className="flex flex-col items-end gap-1.5">
                  <Button
                    variant="outline"
                    size="sm"
                    className="gap-1 whitespace-nowrap"
                    onClick={doFastTest}
                    disabled={decide.isPending || (!sample.trim() && !route.message) || !!noDecisionApi}
                    data-testid="message-rule-fast-test-run"
                  >
                    {decide.isPending ? <Loader2 className="size-3.5 animate-spin" aria-hidden /> : <Play className="size-3.5" aria-hidden />}
                    <Trans>Would it catch this?</Trans>
                  </Button>
                  {verdict && (
                    <VerdictChip {...caughtWord(verdict)} testId="message-rule-fast-test-verdict" />
                  )}
                  {decide.error && <span className="text-xs text-muted-foreground">{errorMessage(decide.error, t`Could not decide`)}</span>}
                </div>
                <span className="col-span-2 text-xs text-muted-foreground">
                  <Trans>One decision, nothing runs.</Trans>
                </span>
                {verdict && <div className="col-span-2 space-y-2" data-testid="message-rule-preview-tags">
                  {tagLinks([...new Set([...draft.message_tags, ...(sourceMessage?.tags ?? [])])])}
                  <button type="button" className="text-xs underline" data-testid="message-rule-preview-back"
                    onClick={() => { if (currentDock) navigation.openDock(currentDock.withOption('preview', null)); }}><Trans>Back to automation</Trans></button>
                </div>}
              </div>
              </> : (
                <button type="button" onClick={() => setConditionOpen(true)} disabled={readOnly} data-testid="message-rule-add-condition"
                  className="inline-flex w-fit items-center gap-1 rounded px-1 text-xs text-muted-foreground hover:text-foreground">
                  <Plus className="size-3.5" aria-hidden />
                  <Trans>Condition</Trans>
                </button>
              )}
            </section>

            {/* Then */}
            <section className="flex flex-col gap-2" data-testid="message-rule-then">
              {preserveThen ? <>
                <h3 className="text-xs font-medium"><Trans>Then</Trans></h3>
                {automation?.then ? <ThenSteps steps={automation.then} /> : <p className="text-sm text-muted-foreground"><Trans>Keep the existing automation actions</Trans></p>}
              </> : <>
              <span className="text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
                <Trans>Then</Trans>
              </span>
              {thenProblem && deepEqual(draft.steps, loaded?.base?.steps) && (
                <p className="rounded-md border border-amber-500/50 bg-amber-500/10 px-2 py-1 text-xs" data-testid="message-rule-then-problem">
                  {thenProblem}
                </p>
              )}
              <ThenStepsEditor steps={draft.steps} onChange={(steps) => setDraft({ steps })} disabled={readOnly} agents={agents.data ?? []} />
              {hasAgent && <p className="text-xs text-muted-foreground">
                <Trans>Steps run in order. An agent gets the message and can reply in the conversation. Only agents that can run on this computer are offered.</Trans>
              </p>}
              </>}
              {hasAgent && <>
              <label className="flex items-center gap-2 text-sm" data-testid="message-rule-report-to">
                <Switch
                  checked={draft.report_to === 'conversation'}
                  disabled={readOnly}
                  onCheckedChange={(on) => setDraft({ report_to: on ? 'conversation' : 'automations' })}
                />
                <span>
                  <Trans>Post the answer in the conversation, for you only</Trans>
                </span>
              </label>
              <p className="text-xs text-muted-foreground">
                <Trans>You can share it with everyone from there. Off: it is posted in this automation's own conversation.</Trans>
              </p>
              </>}
            </section>

            <div className="flex items-center gap-3">
              {!readOnly && (
                <Button onClick={() => void doSave(true)} disabled={saveLocked || (!dirty && !isNew && !saveReturnsTo)} className="gap-1.5" data-testid="automation-save">
                  <Save className="size-4" aria-hidden />
                  <Trans>Save</Trans>
                </Button>
              )}
              {runExisting.data !== undefined ? (
                <button type="button" data-testid="message-rule-run-existing-done"
                  onClick={() => navigation.openDock(DockPointer.forAutomations({ place: 'runs', trigger: triggerId }))}
                  className="inline-flex h-9 items-center gap-1.5 rounded-md px-2 text-sm text-muted-foreground hover:text-foreground">
                  <Check className="size-4 text-green-500" aria-hidden />
                  {onlyMarkRead ? <Trans>{runExisting.data} marked as read</Trans>
                    : onlyArchive ? <Trans>{runExisting.data} archived</Trans>
                    : <Trans>{runExisting.data} queued</Trans>} · <span className="underline"><Trans>View run</Trans></span>
                </button>
              ) : !!existing.data && !readOnly && (
                <Button variant="outline" className="gap-1.5" onClick={() => setConfirmExisting(existing.data ?? 0)} disabled={runExisting.isPending} data-testid="message-rule-run-existing">
                  <Play className="size-4" aria-hidden />
                  <Trans>Run on existing · {existing.data}</Trans>
                </Button>
              )}
              <span className="flex-1" />
              <details className="text-xs text-muted-foreground">
                <summary className="cursor-pointer underline-offset-2 hover:underline" data-testid="message-rule-json">
                  JSON
                </summary>
                <pre className="mt-2 max-w-xl overflow-auto rounded border border-border bg-muted/40 p-2 font-mono text-[11px]">
                  {JSON.stringify(fields, null, 2)}
                </pre>
              </details>
            </div>
          </div>

          {/* Try list */}
          {showCondition && <aside className="flex flex-col gap-3 rounded-lg border border-border bg-muted/20 p-4" data-testid="message-rule-try">
            <div className="flex items-center gap-3">
              <Button variant="outline" size="sm" className="gap-1" onClick={() => void doTry()} disabled={tries.isFetching || saveLocked || !!noDecisionApi} data-testid="message-rule-try-run">
                {tries.isFetching ? <Loader2 className="size-3.5 animate-spin" aria-hidden /> : <Play className="size-3.5" aria-hidden />}
                <Trans>Try it on recent messages</Trans>
              </Button>
              <span className="text-xs text-muted-foreground">
                <Trans>Decides, runs nothing</Trans>
              </span>
            </div>
            {tries.data && tries.data.length === 0 && (
              <p className="text-xs text-muted-foreground">
                <Trans>No recent messages on these channels yet.</Trans>
              </p>
            )}
            {tries.data && tries.data.length > 0 && (
              <ul className="divide-y divide-border rounded-md border border-border bg-background">
                {tries.data.map((row, i) => {
                  // A tag rule is decided by the message's tags: caught or not, nothing in between.
                  const word = byTags ? { ...caughtWord(row.verdict), kind: row.verdict.met ? 'yes' : 'no' } : caughtWord(row.verdict);
                  const messageId = String(row.state.message_id ?? '');
                  return (
                    <li key={messageId || i} className="group grid grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-2 px-2.5 py-1.5 text-xs" data-testid="message-rule-try-row" data-verdict={word.kind}>
                      <span
                        className={cn(
                          'grid size-4 place-items-center rounded-full text-[10px]',
                          word.kind === 'yes' && 'bg-emerald-500/20 text-emerald-600',
                          word.kind === 'unsure' && 'bg-amber-500/20 text-amber-600',
                          word.kind === 'no' && 'bg-muted text-muted-foreground',
                        )}
                        aria-hidden
                      >
                        {word.kind === 'yes' ? <Check className="size-3" /> : word.kind === 'unsure' ? '?' : '–'}
                      </span>
                      <span className="min-w-0 truncate">
                        <span className="font-medium">{String(row.state.sender ?? '').split('<')[0].trim() || t`Someone`}</span>
                        {row.state.subject ? ` · ${row.state.subject}` : ''}
                        <span className="text-muted-foreground"> — {String(row.state.text ?? '').slice(0, 80)}</span>
                      </span>
                      <span className="flex items-center gap-2 whitespace-nowrap text-muted-foreground">
                        {byTags ? (
                          <span className="flex items-center gap-1" title={word.text} data-testid="message-rule-try-tags">
                            {(row.tags ?? []).map((name) => (
                              <span key={name} title={name} style={tagChipStyle(tagColors.get(name))} className="inline-flex h-5 items-center rounded-full border border-border bg-muted/30 px-2 text-[11px] font-medium">
                                {name.split('.').at(-1)}
                              </span>
                            ))}
                            {!row.tags?.length && <Trans>no tag</Trans>}
                          </span>
                        ) : (
                          <span title={word.text} className={cn(word.kind === 'yes' && 'text-foreground')}>
                            {word.sure}%{row.decided_at ? ` · ${t`decided`}` : ''}
                          </span>
                        )}
                        {word.kind === 'yes' && messageId && !row.decided_at && !readOnly && (
                          <button
                            type="button"
                            className="invisible inline-flex items-center gap-1 rounded border border-border px-1.5 py-0.5 text-[11px] group-hover:visible"
                            onClick={() =>
                              runOnce.mutate(
                                { triggerId: triggerId as string, messageId },
                                { onSuccess: () => notify.success({ title: t`Running it once`, message: t`Follow it on the message.` }) },
                              )
                            }
                            data-testid="message-rule-run-on"
                          >
                            <Play className="size-3" aria-hidden />
                            <Trans>Run on this one</Trans>
                          </button>
                        )}
                      </span>
                    </li>
                  );
                })}
              </ul>
            )}
            {tries.error && <p className="text-xs text-muted-foreground">{errorMessage(tries.error, t`Could not try`)}</p>}
            {tries.data && (
              <p className="text-xs text-muted-foreground">
                <Trans>
                  {tries.data.filter((r) => caughtWord(r.verdict).kind === 'yes').length} of {tries.data.length} would be
                  caught. Change the sentence and try again. Hover a caught row to run it for real, once.
                </Trans>
              </p>
            )}
          </aside>}
        </div>
      </div>

      <ConfirmDialog
        open={confirmExisting !== null}
        onOpenChange={(open) => { if (!open) setConfirmExisting(null); }}
        title={t`Run on ${confirmExisting ?? 0} messages?`}
        description={onlyMarkRead
          ? t`Every message tagged ${tagWords}, or a tag under it, that is still unread is marked as read.`
          : onlyArchive
          ? t`Every conversation in the Stream Inbox with a message tagged ${tagWords}, or a tag under it, is archived.`
          : t`Every message tagged ${tagWords}, or a tag under it, that is still unread gets this rule once.`}
        confirmLabel={t`Run`}
        testId="message-rule-run-existing-dialog"
        onConfirm={() => {
          if (!triggerId) return;
          runExisting.mutate(triggerId, {
            onError: (e) => notify.error({ title: t`Could not run`, message: errorMessage(e, t`It did not work`), forceToast: true }),
          });
        }}
      />
      <ConfirmDialog
        open={confirmDelete}
        onOpenChange={setConfirmDelete}
        title={t`Delete this rule?`}
        description={t`Past runs stay in the history.`}
        confirmLabel={t`Delete`}
        variant="destructive"
        onConfirm={() => {
          if (!triggerId) return;
          remove.mutate(triggerId, {
            onSuccess: () => navigation.openDock(DockPointer.forAutomations()),
            onError: (e) => notify.error({ title: t`Could not delete`, message: errorMessage(e, t`It did not work`), forceToast: true }),
          });
        }}
      />
    </div>
  );
}

function VerdictChip({ kind, text, sure, testId }: { kind: string; text: string; sure: number; testId: string }) {
  return (
    <span
      className={cn(
        'inline-flex items-center gap-1 rounded-full border px-2 py-0.5 text-[11px] font-medium',
        kind === 'yes' && 'border-emerald-500/50 bg-emerald-500/10',
        kind === 'unsure' && 'border-amber-500/50 bg-amber-500/10',
        kind === 'no' && 'border-border text-muted-foreground',
      )}
      data-testid={testId}
      data-verdict={kind}
    >
      {kind === 'yes' && <Zap className="size-3" aria-hidden />}
      {text} · {sure}%
    </span>
  );
}
