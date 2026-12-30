/**
 * Add or edit a source. One form, because the fields are identical and a
 * separate editor would be the same code with a different verb on the button.
 *
 * What it deliberately does NOT write: `kind` and `channel`. `sync_source`
 * (flow_sdk/ingest/sync.py) writes both from the driver on the first poll, so a
 * value set here would look authoritative, be owned by nobody, and get silently
 * corrected later. For the agent transport the channel IS `config.connector`,
 * which the form does set — through the field that owns it.
 */
import { useEffect, useMemo, useRef, useState } from 'react';
import { Agent, DataSource, dataContext, type SourceStatus } from '@sdk';
import apiClient from '@sdk/client';
import { CopyButton } from '@src/components/ui/copy-button';
import type { TypeId } from '@sdk';
import { Trans, useLingui } from '@lingui/react/macro';
import { lucideByName } from '@src/lib/lucide-by-name';
import { IconWithBadge } from '@src/components/graph-view/icons/IconWithBadge';
import { useAllocateAgentMailbox } from '@src/hooks/use-allocate-agent-mailbox';
import { useContext as useDataContext } from '@src/hooks/useContext';
import { errorMessage } from '@src/lib/error-message';
import { notify } from '@src/notifications';
import { Button } from '@src/components/ui/button';
import { Dialog } from '@src/components/ui/dialog';
import { SteppedDialogContent, type StepCrumb } from '@src/components/ui/stepped-dialog';
import { Input } from '@src/components/ui/input';
import { Label } from '@src/components/ui/label';
import { Switch } from '@src/components/ui/switch';
import { ScopeBar } from '@src/components/ui/scope-bar';
import { Textarea } from '@src/components/ui/textarea';
import { SetupWizardPanel } from '@src/components/setup-wizard/SetupWizardDialog';
import { SourceSetupPanel } from '@src/components/setup-wizard/SourceSetupDialog';
import { GroupChoice } from './GroupChoice';
import {
  ALLOWED_SENDERS_KEY,
  accountKeyFor,
  buildConfig,
  emptyDraft,
  fieldRules,
  fieldValue,
  pickedFrom,
  pickedIn,
  specFields,
  setUpByWizard,
  validateDraft,
  type SourceDraft,
} from './source-form';
import { ChoiceField } from './ChoiceField';
import { SignInStep } from './SignInStep';
import { OpenFolderButton } from './OpenFolderButton';
import { DesktopTile, TILE_TIP_DELAY, TileSection } from '@src/components/quick-create/QuickCreatePanel';
import { Tooltip, TooltipContent, TooltipTrigger } from '@src/components/ui/tooltip';
import { cn } from '@src/lib/utils';
import {
  groupMembers,
  isChannelOffer,
  offeredSpecs,
  offerOf,
  sourceChoices,
  useSourceSpecs,
  isMessageDriverSpec,
  isObjectDriverSpec,
  type SourceChoice,
} from './use-source-specs';
import { FieldType, type DataSourceChoice, type DataDriver, type DriverOffer, type SpecConfigField } from '@sdk';

function draftFrom(source: DataSource, spec?: DataDriver): SourceDraft {
  const fields: Record<string, string> = {};
  const picked: Record<string, DataSourceChoice[]> = {};
  for (const [key, field] of specFields(spec)) {
    // `allowed_senders` reads the real entity field, never `config` — it was
    // never written there (see `submit`'s extraction below).
    const raw = key === ALLOWED_SENDERS_KEY ? { [key]: source.allowed_senders } : (source.config ?? {});
    fields[key] = fieldValue(key, field, raw);
    if (field.choices) picked[key] = pickedFrom(key, field, raw);
  }
  return {
    name: source.name,
    provider: source.provider,
    account_key: source.account_key,
    // The switch is "not paused", which is NOT "active": a source still in
    // `setup` is unpaused and deliberately not running. Mapping it back through
    // a boolean is why the toggle cannot resolve the lifecycle itself — the
    // backend does (`setEnabled`).
    enabled: source.status !== 'disabled',
    open_to_all: source.open_to_all ?? false,
    poll_interval_seconds: source.poll_interval_seconds,
    window_days: source.window_days,
    thread_timeout_seconds: source.thread_timeout_seconds,
    read_limit_seconds: source.read_limit_seconds ?? null,
    read_only: source.read_only ?? false,
    gitignored: source.gitignored ?? true,
    fields,
    picked,
  };
}

export function DataSourceDialog({
  open,
  onOpenChange,
  editing,
  owner,
  only,
  onlyChoice,
  added,
  initial,
  variant = 'source',
  focus,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** When set, the form edits this source instead of creating one. */
  editing?: DataSource | null;
  /** Who the new source belongs to (a user or an agent). Omitted → the backend
   *  stamps the local user, so every existing caller is unchanged. */
  owner?: TypeId | null;
  /** Narrow the provider tiles — the channels line offers only specs that
   *  `sends`. An empty result renders as a sentence, not a blank picker. */
  only?: (spec: DataDriver) => boolean;
  /** Narrow the tiles themselves: a driver's offered channel is a tile its driver's own may not be. */
  onlyChoice?: (choice: SourceChoice) => boolean;
  /** Tiles already added, by choice key (group, else driver name): drawn disabled, the value is the tooltip. */
  added?: ReadonlyMap<string, string>;
  /** Open on this choice as if its tile had been pressed: a group's ways to connect, else its form. */
  initial?: SourceChoice;
  /** Copy follows the resource being added, not whether providers are filtered. */
  variant?: 'source' | 'channel' | 'calendar';
  /** Open on this setting: its Advanced box shown, the field focused ("Change" on a stopped read). */
  focus?: 'read_limit';
}) {
  const { t } = useLingui();
  // Whatever is INSTALLED, not a hardcoded list: a source added as an asset
  // shows up here with no frontend release.
  const { specs: installed, specFor } = useSourceSpecs();
  const allocateMailbox = useAllocateAgentMailbox();
  // Where a source is saved is the person's choice: "Me" (in no project) or "Project" (the one open here).
  const { project } = useDataContext();
  // Null until they pick — the driver's default stands. Apart from `draft`, which every step back replaces.
  const [placePick, setPlacePick] = useState<'user' | 'project' | null>(null);
  const ownerAgentId = owner?.type === Agent.type ? owner.id : null;
  const offered = offeredSpecs(installed, !!ownerAgentId);
  const specs = only ? offered.filter(only) : offered;
  const [draft, setDraft] = useState<SourceDraft>(() => emptyDraft());
  const [showAdvanced, setShowAdvanced] = useState(focus === 'read_limit');
  // A driver group being chosen ("WhatsApp"): its setup phase shows a card per way to connect.
  const [group, setGroup] = useState('');
  // Where the person is: each step REPLACES the body (``SteppedDialogContent``) — the provider grid, a group's
  // ways to connect, a way's own sign-in, the chosen provider's form — and the setup that follows is one more step
  // after them.
  const [step, setStep] = useState<'provider' | 'choice' | 'signin' | 'form'>('provider');
  // Nothing is wrong with a form nobody has filled in yet. Problems are shown once the person
  // asks to add the source — before that the red box reads as a broken dialog, not as guidance.
  const [tried, setTried] = useState(false);
  const [busy, setBusy] = useState(false);
  // A refused save stays in the dialog, beside the button that failed: a toast can land behind it.
  const [saveError, setSaveError] = useState('');
  const contentRef = useRef<HTMLDivElement>(null);

  // Seed the form once per opening, keyed on WHAT is being edited. `specFor`
  // changes identity on every live `DataDriver` emission, and depending on it
  // re-seeded the draft mid-typing — discarding whatever had been entered. It is
  // read through a ref so the seed still sees the current one without
  // subscribing the effect to it.
  const seedRef = useRef(specFor);
  seedRef.current = specFor;
  // A group's tile opens its ways to connect; any other tile, its form. A channel a driver offers on
  // its own opens the driver's form already set to it, under the channel's name.
  const pickTile = (p: DataDriver, offer?: DriverOffer, picked = false) => {
    // A way to connect the driver's own channel is not told from the config: it is kept as picked.
    const way = offer && !isChannelOffer(offer) ? offer : undefined;
    setWay(way);
    const grouped = !!p.group && !offer && !picked;
    const draft = grouped ? emptyDraft() : emptyDraft(p);
    setGroup(grouped ? p.group : '');
    setPlacePick(null);
    // Named for the channel it is; one more way to the driver's own channel keeps the driver's name.
    const name = offer && isChannelOffer(offer) ? offer.title : draft.name;
    setDraft(offer ? { ...draft, name, fields: { ...draft.fields, ...offer.preset } } : draft);
    // A way with a sign-in of its own asks for it first: the form's lists are read with it.
    setStep(grouped ? 'choice' : way?.dependencies ? 'signin' : 'form');
    // A channel that only needs a sign-in asks nothing on a form: picking it adds it, and its setup follows.
    setAutoAdd(variant === 'channel' && !p.group && !!p.sign_in_title);
  };
  const [autoAdd, setAutoAdd] = useState(false);
  const [way, setWay] = useState<DriverOffer>();
  const initialRef = useRef(initial);
  initialRef.current = initial;
  useEffect(() => {
    if (!open) return;
    if (!editing && initialRef.current)
      pickTile(initialRef.current.spec, initialRef.current.offer, initialRef.current.picked);
    else {
      setDraft(editing ? draftFrom(editing, seedRef.current(editing.provider)) : emptyDraft());
      setGroup('');
      setWay(undefined);
      setStep(editing ? 'form' : 'provider');
    }
    setPlacePick(null);
    setShowAdvanced(focus === 'read_limit');
    setTried(false);
  }, [open, editing, focus]);

  const spec = specFor(draft.provider);
  // The driver's own read limit (family default filled); a driver with none has no field to override.
  const readLimit = spec?.applied_limits?.read_seconds ?? null;
  const channelTitle = spec?.title || draft.provider;
  // One tile per driver group (its first member stands for it), one per ungrouped driver.
  const tiles = onlyChoice ? sourceChoices(specs).filter(onlyChoice) : sourceChoices(specs);
  // The choice of its driver's this source is made from — a channel it is one of, or the way picked to connect:
  // the form then asks only for that choice's fields.
  const offer = way ?? offerOf(spec, draft.fields);
  const asked = ([key, field]: [string, SpecConfigField]) =>
    !field.advanced && (!offer || !!offer.fields?.includes(key));
  // The tile the form is on, by the key `sourceChoices` gave it.
  const chosenKey = offer ? `${draft.provider}:${offer.key}` : group || draft.provider;
  // The agent the cloud creates this account for — no form, nothing to validate. The
  // picker only offers a provisioned provider with an agent owner, so this is that agent.
  const provisioned = !editing && spec?.provisioned ? ownerAgentId : null;
  // The wizard asks for this driver's config — the form asks only for a name, then hands over.
  const byWizard = setUpByWizard(spec, !!editing);
  // Asked only where there is a choice to make: a new source of a person, on a machine that has project folders,
  // whose driver can be saved in one (a calendar is always its person's).
  const asksPlace = !editing && !ownerAgentId && dataContext.caps.localFiles && spec?.supports_projects !== false;
  // A message channel is the person's own; any other data source is the project's.
  const place = asksPlace && project?.typeId ? (placePick ?? (isMessageDriverSpec(spec) ? 'user' : 'project')) : 'user';
  // Where the new source will be saved, shown under "Saved for": the backend names it (scope root + folder).
  const [savedAt, setSavedAt] = useState<{ path: string; folder: string } | null>(null);
  const placeProjectId = asksPlace && place === 'project' ? (project?.typeId?.id ?? '') : '';
  const placeName = draft.name || offer?.title || spec?.title || '';
  useEffect(() => {
    if (!asksPlace) return setSavedAt(null);
    let live = true;
    const query = new URLSearchParams({ name: placeName, project_id: placeProjectId });
    // Asked once typing pauses, not on every keystroke of the name.
    const timer = window.setTimeout(() => {
      void apiClient
        .get<{ path: string; folder: string }>(`/api/v1/data_source/place?${query}`)
        .then((at) => live && setSavedAt(at))
        .catch(() => live && setSavedAt(null));
    }, 300);
    return () => {
      live = false;
      window.clearTimeout(timer);
    };
  }, [asksPlace, placeName, placeProjectId]);
  const [settingUp, setSettingUp] = useState<DataSource | null>(null);
  // A source added that reads through a sign-in (its driver's `auth.connector`): the dialog goes on to its
  // setup — the sign-in asked in place, then its tree — instead of closing on "Added".
  const [settingUpSource, setSettingUpSource] = useState<DataSource | null>(null);
  const needsSignIn = !!spec?.sign_in_title;
  // What a channel's tile asks for is required, whatever the driver's own form requires.
  const problems = useMemo(
    () => (provisioned ? [] : validateDraft(draft, spec, { config: !byWizard, required: offer?.fields })),
    [provisioned, draft, spec, byWizard, offer],
  );

  const setField = (key: string, value: string) =>
    // Typing into a choosable field drops its picks: the two inputs are never both
    // authoritative, and `buildConfig` prefers a pick — so a stale one would silently
    // beat what the person just typed.
    setDraft((d) => ({ ...d, fields: { ...d.fields, [key]: value }, picked: { ...d.picked, [key]: [] } }));

  const setPicked = (key: string, choices: DataSourceChoice[]) =>
    setDraft((d) => ({
      ...d,
      picked: { ...d.picked, [key]: choices },
      // Nothing picked is an empty field: a saved source's old value must not come back from under it.
      fields: choices.length ? d.fields : { ...d.fields, [key]: '' },
    }));

  // The form a sign-in channel skipped: added as soon as its draft is valid; one with a question shows its form.
  useEffect(() => {
    if (!autoAdd || step !== 'form' || busy) return;
    setAutoAdd(false);
    if (problems.length === 0) void submit();
    // `submit` is rebuilt every render; this runs once per pick.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [autoAdd, step, problems, busy]);

  const submit = async () => {
    if (problems.length) return;
    setBusy(true);
    setSaveError('');
    try {
      if (provisioned) {
        // The one provisioned account today is the agent's mailbox; allocating wires
        // the local source itself.
        const owner = await Agent.getById(provisioned);
        if (!owner) throw new Error(t`This agent is gone`);
        const allocated = await allocateMailbox(owner);
        if (allocated) {
          notify.success({ title: t`${spec?.title} is ready`, message: allocated.mailbox?.address || undefined });
          close();
        }
        return;
      }
      const config = buildConfig(draft, spec);
      // `allowed_senders` shares the manifest-driven field/picker machinery
      // (so a provider that offers it gets the same picker-or-type UX as any
      // other choosable field, with no bespoke render code) but it is NOT a
      // `config` entry — it is the entity's own `allowed_senders`.
      // Pull it back out here, the one place a manifest field's destination
      // can differ from `config`.
      const allowedSenders = Array.isArray(config[ALLOWED_SENDERS_KEY])
        ? (config[ALLOWED_SENDERS_KEY] as string[])
        : [];
      delete config[ALLOWED_SENDERS_KEY];
      const account = accountKeyFor(draft, spec);
      if (editing) {
        const nextName = draft.name.trim();
        // Pause / resume is its own verb (`setEnabled`), never a status this save carries: the backend
        // decides where a resumed source lands.
        const toggled = draft.enabled !== (editing.status !== 'disabled');
        const changed =
          editing.name !== nextName ||
          toggled ||
          editing.account_key !== account ||
          JSON.stringify(editing.config ?? {}) !== JSON.stringify(config) ||
          editing.poll_interval_seconds !== draft.poll_interval_seconds ||
          editing.window_days !== draft.window_days ||
          editing.thread_timeout_seconds !== draft.thread_timeout_seconds ||
          (editing.read_limit_seconds ?? null) !== draft.read_limit_seconds ||
          (editing.read_only ?? false) !== draft.read_only ||
          (editing.gitignored ?? true) !== draft.gitignored ||
          JSON.stringify(editing.allowed_senders ?? []) !== JSON.stringify(allowedSenders);
        editing.name = nextName;
        editing.account_key = account;
        editing.config = config;
        editing.poll_interval_seconds = draft.poll_interval_seconds;
        editing.window_days = draft.window_days;
        editing.thread_timeout_seconds = draft.thread_timeout_seconds;
        editing.read_limit_seconds = draft.read_limit_seconds;
        editing.read_only = draft.read_only;
        editing.gitignored = draft.gitignored;
        editing.allowed_senders = allowedSenders;
        await editing.save();
        if (toggled) await editing.setEnabled(draft.enabled);
        if (changed) editing.markEdit();
        notify.success({ title: t`Updated ${editing.name}` });
      } else {
        const source = new DataSource({
          name: draft.name.trim(),
          provider: draft.provider,
          account_key: account,
          config,
          ...(offer?.dependencies && { dependencies: offer.dependencies }),
          // 'new' on purpose: the backend resolves it to `setup` or `active`
          // depending on whether the driver has a verification step, and only
          // it knows which drivers do.
          status: draft.enabled ? 'new' : 'disabled',
          poll_interval_seconds: draft.poll_interval_seconds,
          window_days: draft.window_days,
          thread_timeout_seconds: draft.thread_timeout_seconds,
          read_limit_seconds: draft.read_limit_seconds,
          read_only: draft.read_only,
          gitignored: draft.gitignored,
          owner: owner ? owner.toString() : null,
          allowed_senders: allowedSenders,
        });
        await source.save(place === 'project' && project?.typeId ? [project.typeId] : []);
        // Sync now rather than on the next heartbeat; a source still in setup has nothing to read yet.
        if (source.status === 'active') void source.requestPoll().catch(() => {});
        notify.success({ title: t`Added ${source.name}` });
        if (byWizard) {
          setSettingUp(source); // the form gives way to the setup wizard; closing that closes both
          return;
        }
        // Any source the backend parked in setup (a sign-in, or a driver with its own check) goes
        // straight to that setup, rather than closing on "Added" beside a "Setup required" banner.
        if ((needsSignIn || source.status === 'setup') && source.status !== 'active') {
          setSettingUpSource(source); // the form gives way to its setup: "X is added. It needs one thing…"
          return;
        }
      }
      close();
    } catch (e) {
      setSaveError(errorMessage(e, String(e)));
    } finally {
      setBusy(false);
    }
  };

  // Built once per render, not once per choosable field: `buildConfig` walks the whole
  // spec, so asking it per field rebuilt every other field's value too.
  const draftConfig = useMemo(() => buildConfig(draft, spec), [draft, spec]);

  const renderField = ([key, field]: [string, SpecConfigField]) => {
    const value = draft.fields[key] ?? '';
    const input =
      field.type === FieldType.BOOL ? (
        <Switch
          id={`ds-${key}`}
          checked={value === 'true'}
          onCheckedChange={(on) => setField(key, on ? 'true' : 'false')}
        />
      ) : field.type === FieldType.LINES ? (
        <Textarea
          id={`ds-${key}`}
          rows={3}
          value={value}
          placeholder={field.placeholder || undefined}
          onChange={(e) => setField(key, e.target.value)}
        />
      ) : (
        <Input
          id={`ds-${key}`}
          type={field.type === FieldType.NUMBER ? 'number' : 'text'}
          value={value}
          placeholder={field.placeholder || undefined}
          onChange={(e) => setField(key, e.target.value)}
        />
      );
    const { required, pattern, default: startsAs } = fieldRules(spec, key, offer?.fields);
    const hint = offer?.hints?.[key] || field.hint;
    return (
      <fieldset key={key} className="space-y-1">
        <Label htmlFor={`ds-${key}`}>
          {field.label || key}
          {/* A field that starts on its own default is never left empty: no star. An empty default is no start. */}
          {required && !fieldValue(key, field, { [key]: startsAs }) && <span className="ms-1 text-destructive">*</span>}
        </Label>
        {/* A choosable field hands its own input over as the fallback, so the picker and
            the text box are one decision made in one place rather than two branches here
            that could both be true. */}
        {field.choices ? (
          <ChoiceField
            fieldKey={key}
            field={field}
            provider={draft.provider}
            config={draftConfig}
            offer={way?.key}
            owner={owner?.toString()}
            source={editing?.id}
            picked={pickedIn(draft, key, field)}
            onPicked={(choices) => setPicked(key, choices)}
            fallback={input}
            value={draft.fields[key] ?? ''}
            clearable={!required && !startsAs}
            pattern={pattern}
          />
        ) : (
          input
        )}
        {hint && <p className="whitespace-pre-line text-xs text-muted-foreground">{hint}</p>}
      </fieldset>
    );
  };

  const close = () => onOpenChange(false);
  // Once the closed dialog is off the screen: cleared while it fades out, the form would flash in its place.
  const forgetSetup = () => {
    setSettingUp(null);
    setSettingUpSource(null);
  };
  const toProviders = () => {
    setStep('provider');
    setGroup('');
    setWay(undefined);
    setDraft(emptyDraft());
    setTried(false);
  };
  const toChoice = () => {
    setStep('choice');
    setDraft(emptyDraft());
    setTried(false);
  };
  // The trail: where the person is, and how they got there. Once the source exists (its setup is running) the
  // way back is closed — going back would add it a second time.
  const beforeSetup = !settingUp && !settingUpSource;
  const crumbs: StepCrumb[] = [
    {
      label: editing
        ? t`Edit data source`
        : variant === 'channel'
          ? t`Add a channel`
          : variant === 'calendar'
            ? t`Add a calendar`
            : t`Data sources`,
      onClick: !editing && beforeSetup && step !== 'provider' ? toProviders : undefined,
    },
  ];
  if (group && step !== 'provider')
    crumbs.push({ label: group, onClick: beforeSetup && step === 'form' ? toChoice : undefined });
  // Never an empty crumb: the driver may not be known (yet) — the source's own name stands in.
  const formCrumb = editing ? editing.name : offer?.title || spec?.title || draft.provider || settingUp?.name || '';
  if ((step === 'form' || step === 'signin' || settingUp || settingUpSource) && formCrumb)
    crumbs.push({ label: formCrumb });
  if (settingUp) crumbs.push({ label: t`Connect` });
  if (settingUpSource) crumbs.push({ label: t`Setup` });

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <SteppedDialogContent
        ref={contentRef}
        crumbs={crumbs}
        onCloseAutoFocus={forgetSetup}
        // The provider grid and the ways-to-connect cards share one fixed height so swapping between them never
        // jumps; the form is a few fields, and the same height leaves it mostly empty — it takes its own size.
        className={step === 'form' || step === 'signin' ? 'h-auto max-h-[85vh]' : undefined}
        description={
          step === 'provider' && beforeSetup ? (
            variant === 'channel' ? (
              <Trans>Where people reach this agent — one number, mailbox or chat per channel.</Trans>
            ) : variant === 'calendar' ? (
              <Trans>Calendars that show on this page — one per account.</Trans>
            ) : (
              <Trans>
                A source is one remote stream — one feed, channel, drive or mailbox. It syncs as soon as it is added,
                then on the heartbeat.
              </Trans>
            )
          ) : undefined
        }
        // Every provider tile is a tooltip trigger, and a tooltip opens on focus: auto-focusing
        // the first tile popped its description over the row below it, where it sat on top of
        // the tiles a person was about to click. The dialog itself takes focus instead.
        onOpenAutoFocus={(e) => {
          if (editing) return;
          e.preventDefault();
          contentRef.current?.focus();
        }}
        footer={
          settingUpSource ? (
            <Button variant="ghost" onClick={close} data-testid="ds-setup-later">
              <Trans>Finish later</Trans>
            </Button>
          ) : settingUp ? (
            <Button variant="ghost" onClick={close} data-testid="ds-setup-close">
              <Trans>Close</Trans>
            </Button>
          ) : (
            <>
              {saveError && (
                <p className="me-auto text-xs text-destructive" role="alert" data-testid="ds-save-error">
                  {saveError}
                </p>
              )}
              <Button variant="ghost" onClick={close} disabled={busy}>
                <Trans>Cancel</Trans>
              </Button>
              {step === 'form' && (
                <Button
                  onClick={() => {
                    setTried(true);
                    void submit();
                  }}
                  disabled={busy}
                >
                  {busy
                    ? '…'
                    : editing
                      ? t`Save`
                      : provisioned
                        ? t`Create ${spec?.title}`
                        : byWizard && group
                          ? t`Connect ${group}`
                          : byWizard
                            ? t`Add and set up`
                            : t`Add source`}
                </Button>
              )}
            </>
          )
        }
      >
        {settingUpSource ? (
          <SourceSetupPanel source={settingUpSource} onDone={close} lead />
        ) : settingUp ? (
          <SetupWizardPanel source={settingUp} autoStart />
        ) : step === 'provider' ? (
          <TileSection title={<Trans>Provider</Trans>}>
            {specs.length === 0 && (
              <p className="text-xs text-muted-foreground">
                <Trans>No installed provider can carry a channel.</Trans>
              </p>
            )}
            {tiles.map(({ key, spec: p, label, iconName, badgeName, offer: tileOffer }) => {
              // Through the one source→glyph rule, so the tile a person picks and the
              // card it becomes cannot disagree. No channel here: a provider is being
              // chosen, not one of a multi-channel transport's channels.
              // A group's tile is the choice ("WhatsApp"), so it shows the group's own glyph, not its first member's.
              const Glyph = lucideByName(iconName);
              const Badge = badgeName ? lucideByName(badgeName) : null;
              const chosen = key === chosenKey;
              const addedTip = added?.get(key);
              if (addedTip)
                return (
                  <Tooltip key={key} delayDuration={TILE_TIP_DELAY}>
                    {/* A disabled button gets no hover: the wrapper carries the tip. */}
                    <TooltipTrigger asChild>
                      <span data-testid={`provider-added-${key}`}>
                        <DesktopTile
                          iconSlot={<IconWithBadge Base={Glyph} Badge={Badge} className="h-7 w-7" />}
                          label={label}
                          disabled
                        />
                      </span>
                    </TooltipTrigger>
                    <TooltipContent side="bottom">{addedTip}</TooltipContent>
                  </Tooltip>
                );
              return (
                <Tooltip key={key} delayDuration={TILE_TIP_DELAY}>
                  <TooltipTrigger asChild>
                    <DesktopTile
                      data-testid={
                        tileOffer ? `provider-${key}` : p.group ? `provider-group-${p.group}` : `provider-${p.name}`
                      }
                      iconSlot={<IconWithBadge Base={Glyph} Badge={Badge} className="h-7 w-7" />}
                      label={label}
                      onClick={() => pickTile(p, tileOffer)}
                      className={cn(chosen && 'border-primary bg-accent text-foreground ring-1 ring-primary')}
                    />
                  </TooltipTrigger>
                  {/* What the tile used to spell out underneath. A 10px line
                        of body copy per provider made the grid a wall of text
                        to read before you could pick anything; the sentence is
                        still one hover away, where it answers a question you
                        actually have. */}
                  <TooltipContent side="bottom" className="max-w-[16rem]">
                    <span className="font-medium">{label}</span>
                    {(tileOffer?.description || p.description) && (
                      <span className="mt-0.5 block opacity-90">{tileOffer?.description || p.description}</span>
                    )}
                    {p.sign_in_title && (
                      <span className="mt-1 block opacity-90" data-testid="provider-needs">
                        <Trans>Needs {p.sign_in_title} sign-in</Trans>
                      </span>
                    )}
                  </TooltipContent>
                </Tooltip>
              );
            })}
          </TileSection>
        ) : step === 'choice' ? (
          <GroupChoice
            group={group}
            ways={groupMembers(specs, group).map((driver) => ({ driver }))}
            selected={draft.provider}
            onPick={({ driver }, profile) => {
              setDraft(emptyDraft(driver, profile));
              setStep('form');
            }}
          />
        ) : step === 'signin' && way ? (
          <SignInStep
            provider={draft.provider}
            offer={way.key}
            owner={owner?.toString() ?? null}
            onDone={() => setStep('form')}
          />
        ) : (
          <div className="space-y-4">
            {!editing && !draft.provider ? null : provisioned ? (
              <p className="text-sm text-muted-foreground" data-testid="provisioned-source-note">
                {offer?.description || spec?.description}
              </p>
            ) : (
              <>
                <div className="space-y-1">
                  <Label htmlFor="ds-name">
                    <Trans>Data source name</Trans>
                    <span className="ms-1 text-destructive">*</span>
                  </Label>
                  <Input
                    id="ds-name"
                    value={draft.name}
                    placeholder={offer?.title || spec?.title || undefined}
                    onChange={(e) => setDraft((d) => ({ ...d, name: e.target.value }))}
                  />
                </div>

                {asksPlace && (
                  <div className="space-y-1" data-testid="ds-scope" data-scope={place}>
                    <Label>
                      <Trans>Saved for</Trans>
                    </Label>
                    <ScopeBar
                      value={place}
                      onChange={setPlacePick}
                      options={[
                        { value: 'user', label: t`Me` },
                        {
                          value: 'project',
                          label: t`Project`,
                          disabled: !project?.typeId,
                          title: project?.typeId ? undefined : t`Open a project to save it there`,
                        },
                      ]}
                    />
                    <p className="text-xs text-muted-foreground">
                      {place === 'user'
                        ? t`Yours alone: kept outside every project, never shared with one.`
                        : t`Saved in this project's folder: it goes into git and to everyone who sets the project up.`}
                    </p>
                    {savedAt && (
                      <div className="flex items-center gap-1 text-xs" data-testid="ds-saved-at">
                        <code className="min-w-0 flex-1 truncate rounded bg-muted px-1.5 py-0.5" title={savedAt.path}>
                          {savedAt.path}
                        </code>
                        <CopyButton value={savedAt.path} title={t`Copy path`} testId="ds-saved-at-copy" />
                        <OpenFolderButton path={savedAt.folder} testId="ds-saved-at-open" />
                      </div>
                    )}
                  </div>
                )}

                {byWizard ? (
                  <p
                    className="rounded border bg-muted/30 p-2 text-xs text-muted-foreground"
                    data-testid="ds-by-wizard"
                  >
                    <Trans>A guided setup asks for everything else this channel needs, step by step.</Trans>
                  </p>
                ) : (
                  specFields(spec).filter(asked).map(renderField)
                )}

                <div className="flex items-center justify-between rounded border p-2">
                  <Label htmlFor="ds-enabled" className="text-sm">
                    <Trans>Enabled</Trans>
                  </Label>
                  <Switch
                    id="ds-enabled"
                    checked={draft.enabled}
                    onCheckedChange={(v) => setDraft((d) => ({ ...d, enabled: v }))}
                  />
                </div>

                <button
                  type="button"
                  className="text-xs text-muted-foreground hover:text-foreground"
                  onClick={() => setShowAdvanced((v) => !v)}
                >
                  {showAdvanced ? t`Hide advanced` : t`Advanced`}
                </button>

                {showAdvanced && (
                  <div className="space-y-3 rounded border p-3">
                    {isObjectDriverSpec(spec) && (
                      <>
                        <SwitchRow
                          id="ds-read-only"
                          label={t`Read only`}
                          hint={t`Pull only: edits to the local copy are never written back.`}
                          checked={draft.read_only}
                          onChange={(v) => setDraft((d) => ({ ...d, read_only: v }))}
                        />
                        <SwitchRow
                          id="ds-gitignored"
                          label={t`Keep the local copy out of git`}
                          hint={t`What this source places in the project is added to .gitignore — it may be private.`}
                          checked={draft.gitignored}
                          onChange={(v) => setDraft((d) => ({ ...d, gitignored: v }))}
                        />
                      </>
                    )}
                    <div className="space-y-1">
                      <Label htmlFor="ds-interval">
                        <Trans>Poll interval (seconds)</Trans>
                      </Label>
                      <Input
                        id="ds-interval"
                        type="number"
                        min={60}
                        value={draft.poll_interval_seconds}
                        onChange={(e) => setDraft((d) => ({ ...d, poll_interval_seconds: Number(e.target.value) }))}
                      />
                      <p className="text-xs text-muted-foreground">
                        <Trans>Minimum 60 — the heartbeat only ticks once a minute.</Trans>
                      </p>
                    </div>
                    {readLimit !== null && (
                      <div className="space-y-1">
                        <Label htmlFor="ds-read-limit">
                          <Trans>Read time limit (seconds)</Trans>
                        </Label>
                        <Input
                          id="ds-read-limit"
                          type="number"
                          min={1}
                          autoFocus={focus === 'read_limit'}
                          value={draft.read_limit_seconds ?? ''}
                          placeholder={t`${readLimit} · ${channelTitle} default`}
                          onChange={(e) =>
                            setDraft((d) => ({
                              ...d,
                              read_limit_seconds: e.target.value === '' ? null : Math.round(Number(e.target.value)),
                            }))
                          }
                          data-testid="ds-read-limit"
                        />
                        <p className="text-xs text-muted-foreground">
                          <Trans>
                            Empty — {channelTitle}&apos;s own limit. A read that runs longer fails, and the channel can
                            be pulled again.
                          </Trans>
                        </p>
                      </div>
                    )}
                    <div className="space-y-1">
                      <Label htmlFor="ds-window">
                        <Trans>Window (days)</Trans>
                      </Label>
                      <Input
                        id="ds-window"
                        type="number"
                        min={1}
                        value={draft.window_days}
                        onChange={(e) => setDraft((d) => ({ ...d, window_days: Number(e.target.value) }))}
                      />
                    </div>
                    <div className="space-y-1">
                      <Label htmlFor="ds-thread-timeout">
                        <Trans>Thread timeout (minutes)</Trans>
                      </Label>
                      <Input
                        id="ds-thread-timeout"
                        type="number"
                        min={1}
                        value={draft.thread_timeout_seconds === null ? '' : draft.thread_timeout_seconds / 60}
                        placeholder={t`never`}
                        onChange={(e) =>
                          setDraft((d) => ({
                            ...d,
                            thread_timeout_seconds:
                              e.target.value === '' ? null : Math.round(Number(e.target.value) * 60),
                          }))
                        }
                      />
                      <p className="text-xs text-muted-foreground">
                        <Trans>A thread quiet this long ends; the next message starts a new one. Empty — never.</Trans>
                      </p>
                    </div>
                    <div className="space-y-1">
                      <Label htmlFor="ds-account">
                        <Trans>Account key</Trans>
                      </Label>
                      <Input
                        id="ds-account"
                        value={draft.account_key}
                        placeholder={accountKeyFor(draft) || t`derived from the fields above`}
                        onChange={(e) => setDraft((d) => ({ ...d, account_key: e.target.value }))}
                      />
                      <p className="text-xs text-muted-foreground">
                        <Trans>This source&apos;s remote identity — one source per account.</Trans>
                      </p>
                    </div>
                    {!byWizard &&
                      specFields(spec)
                        .filter(([, f]) => f.advanced)
                        .map(renderField)}
                  </div>
                )}
              </>
            )}

            {tried && problems.length > 0 && (
              <ul className="space-y-1 rounded bg-destructive/10 p-2 text-xs text-destructive">
                {problems.map((p) => (
                  <li key={p}>{p}</li>
                ))}
              </ul>
            )}
          </div>
        )}
      </SteppedDialogContent>
    </Dialog>
  );
}

/** One labelled switch with its hint, as the source form's advanced settings show them. */
function SwitchRow({
  id,
  label,
  hint,
  checked,
  onChange,
}: {
  id: string;
  label: string;
  hint: string;
  checked: boolean;
  onChange: (value: boolean) => void;
}) {
  return (
    <div className="flex items-center justify-between gap-3">
      <div className="space-y-0.5">
        <Label htmlFor={id}>{label}</Label>
        <p className="text-xs text-muted-foreground">{hint}</p>
      </div>
      <Switch id={id} checked={checked} onCheckedChange={onChange} />
    </div>
  );
}
