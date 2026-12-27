/**
 * The attached channels of ONE owner — the local user's stream inbox or an agent's —
 * as a row of round marks with a status dot; the host decides which line it sits on
 * (presence-row pattern): green check = listening, dashed ring = paused. A source a person must act
 * on (`needsPerson`) is NOT a mark: those are counted in one yellow chip before the marks, which
 * lists them (`ChannelWarningsChip`) — never in both places.
 * ONE mark per channel kind (provider + channel, the identity a
 * glyph draws): several sources of one kind share a mark that carries their
 * count, and hovering it lists just those sources with their switches.
 * Clicking a mark shows only that kind (again: everything); ⌘/Ctrl-click adds or
 * removes it.
 *
 * At rest the line carries two controls — plus a call control for each channel that takes calls
 * (`CallControls`, from the driver's `calls`): + adds a source owned by this owner,
 * and the details button opens every channel with its on/off switch and a
 * delete — the settings-list pattern. On/off is the ONE pause/resume verb
 * (`useSourceToggle`); the marks themselves never toggle.
 *
 * One component, several mounts, no knowledge of which owner it serves. Its rows
 * are exactly `DataSource.find_owned(owner)` ∩ MessageSource — the same
 * `sources` query the Data Sources screen and the row chip already share —
 * keyed on the spec's `sends`, not the row's `channel`, so a just-attached
 * source shows before its first poll.
 *
 * A channel the owner has NOT connected is drawn too, while they have connected none of the
 * featured ones (`channelOffers`): the greyed glyph with a "+", which opens the add dialog on
 * that channel. It is the absence of a source, not a state of one, so it never filters.
 */
import { type MouseEvent, type ReactNode, useCallback, useEffect, useMemo, useState } from 'react';
import { Agent, DataSource, type DataDriver, type QueryRequest, TypeId } from '@sdk';
import { NavBadge } from '@src/components/ui/nav-badge';
import { Check, Plus, RefreshCw, SlidersHorizontal, Trash2, TriangleAlert } from 'lucide-react';
import { useLingui } from '@lingui/react/macro';
import { useEntitiesQuery } from '@src/hooks/entity-hooks';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { useSourceVerify } from '@src/components/data-sources/use-source-verify';
import { ViewType } from '@src/types/ViewType';
import { cn } from '@src/lib/utils';
import { Button } from '@src/components/ui/button';
import { ConfirmDialog } from '@src/components/ui/confirm-dialog';
import { HoverCard, HoverCardContent, HoverCardTrigger } from '@src/components/ui/hover-card';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { Switch } from '@src/components/ui/switch';
import { DataSourceDialog } from '@src/components/data-sources/DataSourceDialog';
import { sourceGlyphs } from '@src/components/data-sources/source-icon';
import { useSourceGlyphs } from '@src/components/data-sources/SourceGlyph';
import { IconWithBadge } from '@src/components/graph-view/icons/IconWithBadge';
import {
  type ChannelOffer,
  channelOffers,
  isListedChannel,
  messageChannelChoices,
  choiceKey,
  offerOf,
  useSourceSpecs,
} from '@src/components/data-sources/use-source-specs';
import { ChannelBrowserLine } from '@src/components/data-sources/ChannelBrowserLine';
import { isBrowserError } from '@src/components/data-sources/channel-browser';
import { lucideByName } from '@src/lib/lucide-by-name';
import { SourceSettingsButton } from '@src/components/data-sources/SourceSetupButton';
import { useOwnedSources } from '@src/components/data-sources/use-owned-sources';
import { useSourceDelete } from '@src/components/data-sources/use-source-delete';
import { useSourceToggle } from '@src/components/data-sources/use-source-toggle';
import { CallControls } from '@src/components/voice/CallControls';
import {
  ATTENTION,
  attentionReason,
  type ChannelMark as MarkState,
  markOf,
  needsPerson,
  attentionHeadline,
  attentionText,
} from '@src/components/data-sources/source-attention';
import { openSourceSetup } from '@src/components/setup-wizard/source-setup-store';
import { useSourcePull } from '@src/components/data-sources/source-parts';
import {
  AUTOMATIONS_CHANNEL,
  BUILT_IN_CHANNELS,
  channelKeyOf,
  DIAGNOSIS_CHANNEL,
  FLOWPAD_CHANNEL,
} from './channel-owner';
import flowpadIcon from '@src/assets/flowpad-icon.png';
import { MARK, MARK_BADGE, MARK_GREYED, MARK_SELECTED, MARK_TOOL, ROW_CONTROL } from './marks';

const NO_OFFERS: ChannelOffer[] = [];

/** The owner's message sources, in a stable order — plus the spec lookup the
 *  caller needs to draw them, so a mount holds ONE specs subscription — and the
 *  channels still to connect (`offers`). The stream inbox calls this once and
 *  hands the rows to the line; an agent view calls it to ask "does this owner
 *  have any channel at all". */
export function useAttachedChannels(owner: TypeId | null | undefined) {
  const { specs, specFor, sources: rows, loading } = useOwnedSources(owner ?? null, isListedChannel);
  const ownerKey = owner?.toString() ?? '';
  const forAgent = owner?.type === Agent.type;
  const offers = useMemo(
    // Offered by default to an agent only (its own mailbox); a person's Stream Inbox offers channels in its empty list.
    () => (ownerKey && forAgent ? channelOffers(specs, rows, forAgent) : NO_OFFERS),
    [specs, rows, ownerKey, forAgent],
  );
  const choices = useMemo(
    () => (ownerKey ? messageChannelChoices(specs, forAgent) : NO_OFFERS),
    [specs, ownerKey, forAgent],
  );
  const builtInOffered = useBuiltInEmailOffered(forAgent && choices.some((c) => c.spec.provisioned) ? owner : null);
  return { rows, specFor, offers, choices, builtInOffered, loading };
}

/** Whether the hub can give this agent a provisioned channel (its built-in email): asked once, when one is on offer.
 *  `true` until the hub says otherwise — an unreachable hub is not a "no". */
function useBuiltInEmailOffered(agent: TypeId | null | undefined): boolean {
  const [offered, setOffered] = useState(true);
  const id = agent?.id;
  useEffect(() => {
    if (!id) return;
    let live = true;
    Agent.getById(id)
      .then((found) => found?.mailboxState())
      .then((state) => live && state && setOffered(state.offered !== false))
      .catch(() => undefined);
    return () => {
      live = false;
    };
  }, [id]);
  return offered;
}

type SpecFor = (provider: string) => DataDriver | undefined;

/** Sources of one channel kind, sharing a mark: lit when any of them listens, badged with a warning
 *  when none listens and one needs a person, dashed when all are paused. A source a person must act
 *  on is also counted in the warnings chip. */
interface ChannelGroup {
  key: string;
  provider: string;
  channel: string;
  sources: DataSource[];
  state: MarkState;
}
export function groupChannels(rows: DataSource[]): ChannelGroup[] {
  const groups = new Map<string, DataSource[]>();
  for (const s of rows) {
    const list = groups.get(channelKeyOf(s));
    if (list) list.push(s);
    else groups.set(channelKeyOf(s), [s]);
  }
  return [...groups.entries()]
    .map(([key, sources]) => {
      const marks = sources.map((s) => markOf(attentionReason(s)));
      const state: MarkState = marks.includes('on') ? 'on' : marks.includes('parked') ? 'parked' : 'off';
      return { key, provider: sources[0].provider, channel: sources[0].channel, sources, state };
    })
    .sort((a, b) => a.key.localeCompare(b.key));
}

interface Props {
  owner: TypeId;
  /** Drawn right after the warnings chip, so the chip stays leftmost. */
  leading?: ReactNode;
  /** The owner's message sources and their spec lookup — from ONE
   *  `useAttachedChannels` in the mount, which also filters its list by them. */
  rows: DataSource[];
  /** Every channel the owner added, for the details list — one that has not delivered yet is not a mark,
   *  but its row (and the browser it reads through) is still there to see and change. Absent: `rows`. */
  listed?: DataSource[];
  specFor: SpecFor;
  /** Channels still to connect, drawn after the attached ones (`useAttachedChannels().offers`). */
  offers?: ChannelOffer[];
  /** Channels already added, by choice key → why the add dialog draws them disabled. Absent: every
   *  channel in `rows` is "already added". */
  added?: ReadonlyMap<string, string>;
  /** Whether the hub can give an agent its built-in email (`useAttachedChannels().builtInOffered`). */
  builtInOffered?: boolean;
  /** The built-in channels (Flowpad, Diagnosis, Automations) to draw for a person; all when omitted. The stream
   *  inbox passes only those with a live conversation, so a new user's line starts empty. */
  builtIns?: readonly string[];
  /** Channel keys (`channelKeyOf`) the list is narrowed to; empty = everything. Absent with
   *  `onSelectedChange` where there is no list to narrow (the agent page). */
  selected?: ReadonlySet<string>;
  /** Ids of the sources that hold a conversation. A source a person must act on keeps its mark when it
   *  is one of them, or while the list is narrowed to it — so its filter can always be turned off. */
  delivered?: ReadonlySet<string>;
  onSelectedChange?: (next: Set<string>) => void;
  /** Where there is no list to narrow, a mark press goes here with the channel's key instead of
   *  toggling the filter — the caller opens the owner's stream inbox on that channel. */
  onMarkPress?: (key: string) => void;
  /** Only what is connected: no channel on offer, no "+", no details (the agent page adds them in its Settings). */
  marksOnly?: boolean;
  className?: string;
}

const NO_SELECTION: ReadonlySet<string> = new Set();

export function AttachedChannelsBar({
  owner,
  rows,
  listed,
  specFor,
  offers = NO_OFFERS,
  builtInOffered = true,
  builtIns = BUILT_IN_CHANNELS,
  added,
  selected = NO_SELECTION,
  delivered,
  onSelectedChange,
  onMarkPress,
  marksOnly = false,
  className,
  leading,
}: Props) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  // The add dialog, and the channel it opens on when an offer was pressed.
  const [adding, setAdding] = useState<{ initial?: ChannelOffer } | null>(null);
  const { deleting, setDeleting, remove, confirm } = useSourceDelete();
  const filtering = selected.size > 0;
  // A source a person must act on is counted in the chip. It keeps its mark once it holds a
  // conversation, and while the list is narrowed to it.
  const { flagged, groups } = useMemo(() => {
    const flagged = rows.filter(needsPerson);
    const marked = rows.filter((s) => !needsPerson(s) || delivered?.has(s.id ?? '') || selected.has(channelKeyOf(s)));
    return { flagged, groups: groupChannels(marked) };
  }, [rows, delivered, selected]);
  const { t: tr } = useLingui();
  const addedTips = useMemo(
    () => added ?? addedChannels(rows, specFor, () => tr`This channel is already added`),
    [added, rows, specFor, tr],
  );

  // Every mark is lit (shown) by default. A click shows only that channel, or all again when it is
  // already the only one; ⌘/Ctrl-click adds or removes it. `selected` holds the lit ones while
  // filtering — empty means all lit, so removing the last one shows all again.
  const shows = (channel: string) => owner.type !== Agent.type && builtIns.includes(channel);
  const allKeys = [
    ...(shows(FLOWPAD_CHANNEL) ? [FLOWPAD_CHANNEL] : []),
    ...groups.map((g) => g.key),
    ...[DIAGNOSIS_CHANNEL, AUTOMATIONS_CHANNEL].filter(shows),
  ];
  const lit = (key: string) => !filtering || selected.has(key);
  const pick = (key: string, e: MouseEvent) => {
    if (onMarkPress) return onMarkPress(key);
    let next: Set<string>;
    if (filtering && (e.metaKey || e.ctrlKey)) {
      next = new Set(selected);
      if (next.has(key)) next.delete(key);
      else next.add(key);
    } else {
      next = selected.size === 1 && selected.has(key) ? new Set() : new Set([key]);
    }
    onSelectedChange?.(allKeys.every((k) => next.has(k)) ? new Set() : next);
  };
  // With `onMarkPress` a click opens the channel, so the filter hint would mislead.
  const markHint = onMarkPress ? undefined : t`Click: show only this · ⌘/Ctrl-click: add or remove`;

  const seeAll = (
    <button
      type="button"
      className="w-full border-t border-border/60 px-3 py-2 text-start text-xs text-primary hover:bg-accent"
      onClick={() => navigation.openTab(ViewType.DATA_SOURCES)}
      data-testid="attached-channels-see-all"
    >
      {t`See all sources`}
    </button>
  );

  return (
    <div
      className={cn('flex min-w-0 items-center gap-2', className)}
      data-testid="attached-channels"
      data-owner={owner.toString()}
      data-filtering={filtering}
      role="toolbar"
      aria-label={t`Attached channels`}
    >
      {flagged.length > 0 && (
        <ChannelWarningsChip sources={flagged} specFor={specFor} onDelete={setDeleting} footer={seeAll} />
      )}
      {leading}
      {shows(FLOWPAD_CHANNEL) && (
        <BuiltInMark
          channel={FLOWPAD_CHANNEL}
          label={t`Flowpad — standard messages`}
          glyph={<img src={flowpadIcon} alt="" className="size-[17px] rounded-sm" />}
          pressed={lit(FLOWPAD_CHANNEL)}
          selected={filtering && selected.has(FLOWPAD_CHANNEL)}
          onClick={(e) => pick(FLOWPAD_CHANNEL, e)}
          hint={markHint}
        />
      )}
      {groups.map((group) => (
        <ChannelMark
          key={group.key}
          group={group}
          spec={specFor(group.provider)}
          pressed={lit(group.key)}
          selected={filtering && selected.has(group.key)}
          onClick={(e) => pick(group.key, e)}
          hint={markHint}
          onDelete={setDeleting}
        />
      ))}
      {/* A person's own StreamInbox also narrows to Diagnosis: Diagnose & fix and the help desk it may go to. */}
      {shows(DIAGNOSIS_CHANNEL) && (
        <BuiltInMark
          channel={DIAGNOSIS_CHANNEL}
          label={t`Diagnosis — diagnoses and the help desk`}
          glyph={<DiagnosisGlyph />}
          pressed={lit(DIAGNOSIS_CHANNEL)}
          selected={filtering && selected.has(DIAGNOSIS_CHANNEL)}
          onClick={(e) => pick(DIAGNOSIS_CHANNEL, e)}
          hint={markHint}
        />
      )}
      {shows(AUTOMATIONS_CHANNEL) && (
        <BuiltInMark
          channel={AUTOMATIONS_CHANNEL}
          label={t`Automations — what your automations report`}
          glyph={<AutomationsGlyph />}
          pressed={lit(AUTOMATIONS_CHANNEL)}
          selected={filtering && selected.has(AUTOMATIONS_CHANNEL)}
          onClick={(e) => pick(AUTOMATIONS_CHANNEL, e)}
          hint={markHint}
        />
      )}
      {!marksOnly && (
        <>
          {offers.map((offer) => (
            <ChannelOfferMark
              key={offer.key}
              offer={offer}
              unavailable={!!offer.spec.provisioned && !builtInOffered}
              onConnect={() => setAdding({ initial: offer })}
            />
          ))}
          <CallControls rows={rows} specFor={specFor} />
          <Button
            variant="ghost"
            size="icon"
            className={ROW_CONTROL}
            onClick={() => setAdding({})}
            aria-label={t`Add a source`}
            data-testid="attached-channels-add"
          >
            <Plus />
          </Button>
          <Popover>
            <PopoverTrigger asChild>
              <Button
                variant="ghost"
                size="icon"
                className={ROW_CONTROL}
                aria-label={t`Channel details`}
                data-testid="attached-channels-details"
              >
                <SlidersHorizontal />
              </Button>
            </PopoverTrigger>
            {/* `onFocusOutside` is refused: flipping a switch disables it while it
                  saves, focus falls to the body, and Radix would read that as
                  "clicked elsewhere" and close the list mid-action. */}
            <PopoverContent align="end" className="w-72 p-0" onFocusOutside={(e) => e.preventDefault()}>
              <ChannelList
                title={t`Channels`}
                sources={listed ?? rows}
                specFor={specFor}
                onDelete={setDeleting}
                footer={seeAll}
              />
            </PopoverContent>
          </Popover>
        </>
      )}
      {adding && (
        <AddChannelDialog owner={owner} initial={adding.initial} added={addedTips} onClose={() => setAdding(null)} />
      )}
      <ConfirmDialog
        open={!!deleting}
        onOpenChange={(next) => !next && setDeleting(null)}
        variant="destructive"
        {...confirm}
        onConfirm={() => deleting && void remove(deleting)}
      />
    </div>
  );
}

const MARK_HOVER = { openDelay: 150, closeDelay: 120 };

/** Every source a person must act on, as ONE chip with their count; opening it lists them with the
 *  same rows the details popover shows (the reason is the control that recovers it). */
export function ChannelWarningsChip({
  sources,
  specFor,
  onDelete,
  footer,
  label,
}: {
  sources: DataSource[];
  specFor: SpecFor;
  onDelete: (source: DataSource) => void;
  footer: ReactNode;
  /** What the chip says of them, when they are not channels (calendars). */
  label?: string;
}) {
  const { t } = useLingui();
  const count = sources.length;
  const said = label ?? t`${count} channels need attention`;
  return (
    <Popover>
      <PopoverTrigger asChild>
        <button
          type="button"
          className={cn(
            MARK,
            MARK_TOOL,
            'border-yellow-500/60 bg-background text-yellow-600 hover:border-yellow-500 dark:text-yellow-400',
          )}
          aria-label={said}
          title={said}
          data-testid="channel-warnings-chip"
        >
          <TriangleAlert className="size-3.5" />
          <NavBadge count={count} className="-end-1 -top-1 border-2 border-background bg-yellow-500 text-white" />
        </button>
      </PopoverTrigger>
      {/* `onFocusOutside` is refused for the same reason as the details popover below. */}
      <PopoverContent align="end" className="w-72 p-0" onFocusOutside={(e) => e.preventDefault()}>
        <ChannelList
          title={t`Needs attention · ${count}`}
          sources={sources}
          specFor={specFor}
          onDelete={onDelete}
          footer={footer}
        />
      </PopoverContent>
    </Popover>
  );
}

/** Channels already added, by choice key (group, else driver name) → the tooltip their disabled tile shows. */
export function addedChannels(
  rows: DataSource[],
  specFor: SpecFor,
  tipFor: (sources: DataSource[]) => string,
): Map<string, string> {
  const byKey = new Map<string, DataSource[]>();
  for (const s of rows) {
    const spec = specFor(s.provider);
    const key = spec ? choiceKey(spec) : s.provider;
    byKey.set(key, [...(byKey.get(key) ?? []), s]);
  }
  return new Map([...byKey].map(([key, sources]) => [key, tipFor(sources)]));
}

/** The add dialog of a channel line and of the empty list — the same message channels (`messageChannelChoices`),
 *  an added one drawn disabled with its reason. */
function AddChannelDialog({
  owner,
  initial,
  added,
  onClose,
}: {
  owner: TypeId;
  /** The channel whose mark was pressed: the dialog opens on it. */
  initial?: ChannelOffer;
  added?: ReadonlyMap<string, string>;
  onClose: () => void;
}) {
  const { specs } = useSourceSpecs();
  const offered = useMemo(
    () => new Set(messageChannelChoices(specs, owner.type === Agent.type).map((c) => c.key)),
    [specs, owner],
  );
  const onlyChoice = useCallback((choice: ChannelOffer) => offered.has(choice.key), [offered]);
  return (
    <DataSourceDialog
      open
      onOpenChange={(next) => !next && onClose()}
      owner={owner}
      onlyChoice={onlyChoice}
      added={added}
      initial={initial}
      variant="channel"
    />
  );
}

function DiagnosisGlyph() {
  const { Base } = sourceGlyphs({ icon_name: 'Stethoscope' }, DIAGNOSIS_CHANNEL);
  return <Base className="size-[17px]" />;
}

export function AutomationsGlyph() {
  const { Base } = sourceGlyphs({ icon_name: 'Zap' }, AUTOMATIONS_CHANNEL);
  return <Base className="size-[17px]" />;
}

/** A mark for a channel no data source delivers (Flowpad, Diagnosis): no listening state — it only
 *  narrows the list to the conversations that carry that channel. */
export function BuiltInMark({
  channel,
  label,
  glyph,
  pressed,
  selected,
  onClick,
  hint,
  badge,
}: {
  channel: string;
  label: string;
  glyph: ReactNode;
  pressed: boolean;
  selected?: boolean;
  onClick: (e: MouseEvent) => void;
  hint?: string;
  badge?: ReactNode;
}) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={pressed}
      aria-label={label}
      aria-description={hint}
      title={hint ? `${label}\n${hint}` : label}
      className={cn(MARK, 'border-border bg-background', !pressed && MARK_GREYED, selected && MARK_SELECTED)}
      data-testid="attached-channel"
      data-provider={channel}
    >
      {glyph}
      {badge}
    </button>
  );
}

/** A channel kind's name: its driver's title, else the provider. */
const channelTitle = (spec: DataDriver | undefined, provider: string) => spec?.title || provider;

/** One round mark per channel kind: the brand glyph, a status dot, a count when
 *  several sources share it, and — while filtering — a ring on the ones the
 *  list is narrowed to. Hovering lists just this kind's sources with their
 *  switches, the same rows the details popover shows for all. */
function ChannelMark({
  group,
  spec,
  pressed,
  selected,
  onClick,
  hint,
  onDelete,
}: {
  group: ChannelGroup;
  spec: DataDriver | undefined;
  pressed: boolean;
  selected?: boolean;
  onClick: (e: MouseEvent) => void;
  hint?: string;
  onDelete: (source: DataSource) => void;
}) {
  const { t } = useLingui();
  // The channel's mark, badged with whose way it is (Flow's), as on the data source rows.
  const { Base, Badge } = useSourceGlyphs()(spec, group.channel, group.sources.length === 1 ? group.sources[0].id : null);
  const { state } = group;
  const count = group.sources.length;
  const title = channelTitle(spec, group.provider);
  // Inline, not a helper taking `t`: the lingui macro only compiles a `t` it can
  // see come from `useLingui()`.
  const stateLabel = state === 'on' ? t`listening` : state === 'parked' ? t`needs attention` : t`paused`;
  return (
    <HoverCard {...MARK_HOVER}>
      <HoverCardTrigger asChild>
        <button
          type="button"
          onClick={onClick}
          aria-pressed={pressed}
          aria-description={hint}
          aria-label={`${count === 1 ? group.sources[0].name || title : `${title} × ${count}`} · ${stateLabel}`}
          className={cn(
            MARK,
            'bg-background',
            state === 'off' ? 'border-dashed border-border' : 'border-border',
            (!pressed || state === 'off') && MARK_GREYED,
            selected && MARK_SELECTED,
          )}
          data-testid="attached-channel"
          data-provider={group.provider}
          data-count={count}
          data-state={state}
        >
          {/* The badge sits top-right here: bottom-right is the listening dot's. */}
          <IconWithBadge Base={Base} Badge={Badge} className="size-[17px]" badgeClassName="-top-1 bottom-auto" />
          {state === 'on' && (
            <span
              className={cn(MARK_BADGE, 'grid size-3.5 place-items-center bg-emerald-500 text-white')}
              data-testid="attached-channel-on"
            >
              <Check className="size-2" strokeWidth={4} />
            </span>
          )}
          {state === 'parked' && (
            <span
              className={cn(MARK_BADGE, 'grid size-3.5 place-items-center bg-yellow-500 text-white')}
              data-testid="attached-channel-warning"
            >
              <TriangleAlert className="size-2" strokeWidth={3} />
            </span>
          )}
          {count > 1 && (
            <span
              className="absolute -start-1 -top-1 min-w-4 rounded-full border-2 border-background bg-muted px-1 text-[9px] font-semibold tabular-nums leading-3 text-foreground"
              data-testid="attached-channel-count"
            >
              {count}
            </span>
          )}
        </button>
      </HoverCardTrigger>
      <HoverCardContent align="start" className="w-72 p-0">
        <ChannelList
          title={`${title} · ${stateLabel}`}
          sources={group.sources}
          specFor={specFor(spec)}
          onDelete={onDelete}
        />
      </HoverCardContent>
    </HoverCard>
  );
}

/** A channel still to connect: the greyed glyph with a "+" where an attached mark carries its
 *  status dot. Pressing it opens the add dialog on that channel; hovering says what it is for. */
function ChannelOfferMark({
  offer,
  onConnect,
  unavailable = false,
}: {
  offer: ChannelOffer;
  onConnect: () => void;
  /** The hub does not offer this channel: shown, disabled, with why — never a failed click. */
  unavailable?: boolean;
}) {
  const { t } = useLingui();
  const Glyph = lucideByName(offer.iconName);
  const { label } = offer;
  return (
    <HoverCard {...MARK_HOVER}>
      <HoverCardTrigger asChild>
        <button
          type="button"
          onClick={unavailable ? undefined : onConnect}
          aria-disabled={unavailable || undefined}
          aria-label={unavailable ? t`${label} is off on this hub` : t`Connect ${label}`}
          className={cn(
            MARK,
            MARK_GREYED,
            'border-transparent bg-muted/50',
            unavailable
              ? 'cursor-not-allowed opacity-40'
              : 'hover:[&>:first-child]:opacity-100 hover:[&>:first-child]:grayscale-0',
          )}
          data-testid="channel-offer"
          data-channel={offer.key}
          data-unavailable={unavailable || undefined}
        >
          <IconWithBadge
            Base={Glyph}
            Badge={offer.badgeName ? lucideByName(offer.badgeName) : null}
            className="size-[17px]"
          />
          {!unavailable && (
            <span className={cn(MARK_BADGE, 'grid size-3.5 place-items-center bg-muted-foreground text-background')}>
              <Plus className="size-2.5" strokeWidth={3} />
            </span>
          )}
        </button>
      </HoverCardTrigger>
      <HoverCardContent align="start" className="w-64 space-y-2 p-3 text-[13px]" data-testid="channel-offer-card">
        {unavailable ? (
          <>
            <div className="font-medium">{t`${label} is off on this hub`}</div>
            <div className="text-muted-foreground">{t`Whoever runs the hub can turn it on. Gmail works here meanwhile.`}</div>
          </>
        ) : (
          <>
            <div>{t`Get your ${label} messages here, and answer them from Flowpad.`}</div>
            <Button size="sm" onClick={onConnect} data-testid="channel-offer-connect">
              {t`Connect ${label}`}
            </Button>
          </>
        )}
      </HoverCardContent>
    </HoverCard>
  );
}

/** The channels still to connect, as the empty list offers them: one button each, and the add
 *  dialog it opens. Draws nothing when there is none to offer. */
export function ConnectChannelPrompt({
  owner,
  offers,
  title,
  added,
}: {
  owner: TypeId;
  offers: ChannelOffer[];
  title?: string;
  /** Channels already added, by choice key → the tooltip their disabled button shows. */
  added?: ReadonlyMap<string, string>;
}) {
  const { t } = useLingui();
  const [initial, setInitial] = useState<ChannelOffer | null>(null);
  if (offers.length === 0) return null;
  return (
    <div className="flex flex-col items-center gap-2" data-testid="connect-channel-prompt">
      <span className="text-sm text-foreground">{title ?? t`Get your messages here`}</span>
      <div className="flex flex-wrap justify-center gap-2">
        {offers.map((offer) => {
          const Glyph = lucideByName(offer.iconName);
          const { label } = offer;
          const addedTip = added?.get(offer.key);
          return (
            // A disabled button gets no hover, so the reason sits on its wrapper.
            <span key={offer.key} title={addedTip}>
              <Button
                variant="outline"
                size="sm"
                disabled={addedTip !== undefined}
                onClick={() => setInitial(offer)}
                data-testid="connect-channel"
                data-channel={offer.key}
              >
                <IconWithBadge
                  Base={Glyph}
                  Badge={offer.badgeName ? lucideByName(offer.badgeName) : null}
                  className="me-1.5 size-3.5"
                />
                {t`Connect ${label}`}
              </Button>
            </span>
          );
        })}
      </div>
      {initial && <AddChannelDialog owner={owner} initial={initial} added={added} onClose={() => setInitial(null)} />}
    </div>
  );
}

/** Reports whether `request` (a limit-1 query) finds a conversation, under `id`; draws nothing. One per channel,
 *  as a hook cannot loop. */
export function ConversationProbe({
  id,
  request,
  onResult,
}: {
  id: string;
  request: QueryRequest;
  onResult: (id: string, has: boolean) => void;
}) {
  const { data = [], isSuccess } = useEntitiesQuery(request);
  const has = data.length > 0;
  useEffect(() => {
    if (isSuccess) onResult(id, has);
  }, [isSuccess, has, id, onResult]);
  return null;
}

/** The one list every channel panel shows: a header, a `ChannelRow` per source, an
 *  optional footer. The hover card scopes it to one kind, the popover and the
 *  agent page's Channels tab to all. */
export function ChannelList({
  title,
  sources,
  specFor,
  onDelete,
  footer,
}: {
  title: string;
  sources: DataSource[];
  specFor: SpecFor;
  onDelete: (source: DataSource) => void;
  footer?: ReactNode;
}) {
  const { t } = useLingui();
  return (
    <>
      <div className="px-3 pb-1 pt-2.5 font-mono text-[10px] uppercase tracking-wider text-muted-foreground">
        {title}
      </div>
      {sources.map((source) => (
        <ChannelRow key={source.id} source={source} spec={specFor(source.provider)} onDelete={() => onDelete(source)} />
      ))}
      {sources.length === 0 && (
        <div className="px-3 py-2 text-xs text-muted-foreground">{t`No channel is attached yet.`}</div>
      )}
      {footer}
    </>
  );
}

/** A spec already in hand, as the lookup `ChannelList` expects. */
const specFor =
  (spec: DataDriver | undefined): SpecFor =>
  () =>
    spec;

/** One line of a channel list: glyph, name, why it is not delivering, the on/off
 *  switch and a delete. For a row a person must act on, the reason IS the control —
 *  pressing it runs the verb that recovers that kind (`ATTENTION[kind].verb`); a source in
 *  setup reads "Setup required" and pressing it opens its Setup. */
function ChannelRow({
  source,
  spec,
  onDelete,
}: {
  source: DataSource;
  spec: DataDriver | undefined;
  onDelete: () => void;
}) {
  const { t } = useLingui();
  const { toggle, busy } = useSourceToggle(source);
  const { verify, busy: verifying } = useSourceVerify(source);
  const { pull, pulling } = useSourcePull(source);
  const { Base, Badge } = useSourceGlyphs()(spec, source.channel, source.id);
  const attention = attentionReason(source);
  const state = markOf(attention);
  // The words stay the foreground colour (coloured text on a dark theme does not read); the strip
  // above the list says the same thing at full width. A paused row needs no line: its switch says it.
  const flagged = attention && state === 'parked' ? attention : null;
  // A channel read through a browser shows that browser on a line under its row: name, status, one button.
  const offer = offerOf(spec, (source.config ?? {}) as Record<string, string | undefined>);
  const readsThroughBrowser = !!offer?.fields?.includes('browser');
  const recover = {
    setup: { label: t`Setup`, run: () => openSourceSetup(source), busy: false },
    verify: { label: t`Verify`, run: verify, busy: verifying },
    resume: { label: t`Resume`, run: toggle, busy },
    pull: { label: t`Pull`, run: pull, busy: pulling },
  }[flagged ? ATTENTION[flagged.kind].verb : 'verify'];
  return (
    <>
      <div
        className="flex items-center gap-2.5 px-3 py-2 text-[13px]"
        data-testid="attached-channel-row"
        data-provider={source.provider}
      >
        <IconWithBadge Base={Base} Badge={Badge} className="size-4 shrink-0" />
        <span className="min-w-0 flex-1">
          <span className="block truncate">{source.name || source.provider}</span>
          {/* Which account it is — the connected phone, the mailbox address. */}
          {source.account_key && (
            <span className="block truncate text-[11px] text-muted-foreground" data-testid="attached-channel-account">
              {source.account_key}
            </span>
          )}
          {flagged && !(readsThroughBrowser && isBrowserError(source.error_code)) && (
            <button
              type="button"
              onClick={() => void recover.run()}
              disabled={recover.busy}
              title={`${recover.label}: ${attentionText(flagged)}`}
              className="block w-full truncate text-left text-[11px] underline decoration-dotted underline-offset-2 hover:decoration-solid disabled:opacity-60"
              data-testid="attached-channel-verify"
            >
              {attentionHeadline(flagged)}
            </button>
          )}
        </span>
        <Switch
          checked={state !== 'off'}
          aria-busy={busy || undefined}
          onClick={(e) => e.stopPropagation()}
          onCheckedChange={() => void toggle()}
          aria-label={t`Listen on ${source.name || source.provider}`}
          data-testid="attached-channel-switch"
        />
        {/* Refresh: a source past setup pulls now; one in setup re-checks its status (Verify), since nothing polls it. */}
        {state !== 'off' &&
          (source.needsSetup ? (
            <button
              type="button"
              onClick={() => void verify()}
              disabled={verifying}
              className="rounded p-1 text-muted-foreground hover:bg-accent hover:text-foreground disabled:opacity-60"
              aria-label={t`Check ${source.name || source.provider} again`}
              title={t`Check again`}
              data-testid="attached-channel-recheck"
            >
              <RefreshCw className={cn('size-3.5', verifying && 'animate-spin')} />
            </button>
          ) : (
            <button
              type="button"
              onClick={() => void pull()}
              disabled={pulling}
              className="rounded p-1 text-muted-foreground hover:bg-accent hover:text-foreground disabled:opacity-60"
              aria-label={t`Pull changes now from ${source.name || source.provider}`}
              title={t`Pull changes now`}
              data-testid="attached-channel-pull"
            >
              <RefreshCw className={cn('size-3.5', pulling && 'animate-spin')} />
            </button>
          ))}
        <SourceSettingsButton source={source} testId="attached-channel-settings" />
        <button
          type="button"
          onClick={onDelete}
          className="rounded p-1 text-muted-foreground hover:bg-accent hover:text-destructive"
          aria-label={t`Remove ${source.name || source.provider}`}
          data-testid="attached-channel-delete"
        >
          <Trash2 className="size-3.5" />
        </button>
      </div>
      {readsThroughBrowser && (
        <ChannelBrowserLine
          source={source}
          channel={offer?.title || source.name || source.provider}
          signInUrl={offer?.sign_in_url ?? ''}
          onChanged={() => void pull()}
        />
      )}
    </>
  );
}
