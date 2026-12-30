/**
 * The Icon Builder's page, beside its chat (docs/icons.md, "An icon somebody makes"): the icons the agent drew, the chosen
 * one at real size, and where it will be saved.
 *
 *   Icon for Helper's tab                     SVG · 24 × 24
 *   [1 Square robot] [2 Talking robot] [3 Round robot ✓ ⤓]
 *   [ Change it: rounder, no antennae…  ↑ ]  [+ 3 more]
 *   Real size                Save in  (•) My icons  ( ) acme
 *   Tab 14 px  ▓ ░           ~/agentic-assets/…/round-robot.svg
 *                            [ Save and use on Helper's tab ]
 *
 * The drawings are kept on the chat (`icon_drafts`), so a reload finds them. What the person asks for here goes to the
 * chat as their message; saving and undoing do not need the agent, and are told to it.
 */
import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { useMutation, useQuery } from '@tanstack/react-query';
import {
  dataContext,
  DataSource,
  FSRef,
  iconDraftsOf,
  iconPlaces,
  saveIconDraft,
  TypeId,
  undoIconDraft,
  type IconDraft,
  type IconOwner,
} from '@sdk';
import { ensureIconStyles } from '@sdk/icons';
import { isWorking } from '@sdk/process/session-status';
import { ArrowUp, Check, CircleAlert, Download, Folder, Loader2, Plus, Tag, Undo2 } from 'lucide-react';
import { Button } from '@src/components/ui/button';
import { CopyButton } from '@src/components/ui/copy-button';
import { useVibeTask } from '@src/components/vibe-button/VibeButton';
import { useChatBeside, useTellChat } from '@src/hooks/use-chat-beside';
import { errorMessage } from '@src/lib/error-message';
import { cn } from '@src/lib/utils';
import { LOCAL_COMPUTE_NODE } from '@src/navigation/asset-doc-types';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { notify } from '@src/notifications';
import { useSyncTranscriptTabName } from '@src/tabs/use-tab-manager';
import { DraftIcon, IconAtRealSize } from './IconAtRealSize';
import { downloadIcon, ICON_FILES, type IconFile } from './icon-files';
import { makeIconTask } from './make-icon-task';

const HEADING = 'mb-2 text-xs font-semibold text-muted-foreground';
const LINE = 'flex min-h-10 items-center gap-2.5 rounded-lg border px-3 py-1.5';

/** `24 × 24`, from the drawing's own viewBox. */
function unitsOf(svg: string): string | null {
  const box = /viewBox\s*=\s*["']\s*[-\d.]+[\s,]+[-\d.]+[\s,]+([\d.]+)[\s,]+([\d.]+)/.exec(svg);
  return box && `${box[1]} × ${box[2]}`;
}

/** The person's typed id, or nothing: an address can say anything. */
const typeIdOf = (said: string): TypeId | null => {
  try {
    return said ? new TypeId(said) : null;
  } catch {
    return null;
  }
};

export function IconBuilderPage() {
  const { t } = useLingui();
  const { currentDock } = useDockNavigation();
  const chat = useChatBeside();
  const kept = iconDraftsOf(chat);
  // The chat knows what it draws for. Before its first drawing, and with no chat, the address says it.
  const chatKnows = !!kept.target || kept.drafts.length > 0;
  const forId = chatKnows ? kept.target : (currentDock?.options?.for ?? '');
  const tab = chatKnows ? kept.tab : currentDock?.options?.tab === '1';
  const target = useMemo(() => typeIdOf(forId), [forId]);
  const { drafts, saved } = kept;

  const [picked, setPicked] = useState<number | null>(null);
  /** How many icons were asked for and are not here yet. */
  const [asked, setAsked] = useState(0);
  const [to, setTo] = useState<IconOwner | null>(null);
  const [files, setFiles] = useState(false);
  useEffect(() => ensureIconStyles(), []);

  const number = Math.min(picked ?? kept.chosen ?? 1, drafts.length);
  const draft: IconDraft | undefined = drafts[number - 1];
  const isSaved = !!saved && kept.chosen === number;

  // One new icon is a change, and shows itself; "3 more" leaves the choice alone.
  const drawn = drafts.length;
  const before = useRef(drawn);
  useEffect(() => {
    if (drawn === before.current) return;
    if (drawn === before.current + 1) setPicked(drawn);
    before.current = drawn;
    setAsked(0);
  }, [drawn]);

  const subject = target ?? chat?.typeId ?? null;
  const { data: at } = useQuery({
    queryKey: ['icon-places', subject?.toString(), tab, draft?.name, saved?.file],
    queryFn: () => iconPlaces(subject!, draft?.name ?? '', tab),
    enabled: !!subject,
    placeholderData: (last) => last,
  });
  const name = target ? (at?.for ?? '') : '';
  const places = at?.places ?? [];
  const place = places.find((p) => p.to === to) ?? places[0];
  const plural = /s$/i.test(name); // "Customers' icon"
  const on = tab ? (plural ? t`${name}' tab` : t`${name}'s tab`) : name;
  const nameOf = (owner: IconOwner | '', projectName: string) => (owner === 'mine' ? t`My icons` : projectName);
  const savedIn = saved && nameOf(saved.to, saved.place);

  useSyncTranscriptTabName(
    chat ? currentDock?.tabHash : null,
    target ? (name ? (plural ? t`${name}' icon` : t`${name}'s icon`) : null) : t`New icon`,
  );
  useTellChat(
    chat,
    at || !subject
      ? {
          page: 'icon-builder',
          for: forId || null,
          for_its_tab: tab,
          name: name || null,
          icons: drafts.map((d, i) => `${i + 1}: ${d.name}`),
          chosen: draft ? number : null,
          save_in: place?.name ?? null,
          saved: saved && { number: kept.chosen, icon: saved.icon, in: saved.place || null },
        }
      : null,
  );

  const vibe = useVibeTask(chat ? null : makeIconTask(target ?? undefined, tab));
  /** What the person wants, as their message; with no chat yet, it opens one. */
  const ask = (text: string, count: number) => {
    if (!chat) return vibe.open(text);
    setAsked(count);
    void chat
      .promptOrEnqueue(text)
      .catch((error: unknown) => {
        setAsked(0);
        notify.error({ title: t`The chat did not get your message`, message: errorMessage(error, t`Try again`) });
      });
  };
  const working = isWorking(chat?.status);
  const wasWorking = useRef(false);
  useEffect(() => {
    if (wasWorking.current && !working) setAsked(0); // the turn is over: nothing more is coming
    wasWorking.current = working;
  }, [working]);
  const coming = asked || (working && !drawn ? 3 : 0);

  const save = useMutation({
    mutationFn: (owner: IconOwner | undefined) => saveIconDraft(chat!.typeId, number, owner),
    onSuccess: (done) => {
      if (done.to) setTo(done.to);
      const where = nameOf(done.to, done.place);
      const said = where ? t`Save ${number} in ${where}` : t`Use ${number} on ${on}`;
      void chat!.promptOrEnqueue(said).catch((error) => console.error('[IconBuilder] could not tell the chat', error));
    },
  });
  const undo = useMutation({
    // The number goes along: by the answer, the chat may already say that nothing is chosen.
    mutationFn: (chosen: number) => undoIconDraft(chat!.typeId).then(() => chosen),
    onSuccess: setPicked,
    onError: (error) => notify.error({ title: t`It could not be undone`, message: errorMessage(error, t`Try again`) }),
  });
  const choose = (n: number) => {
    setPicked(n);
    setFiles(false);
    save.reset();
  };
  const moveTo = (owner: IconOwner) => {
    setTo(owner);
    save.reset();
  };

  const ideas =
    target?.type === DataSource.type
      ? [t`A briefcase`, t`A paper plane`, t`An open envelope`]
      : target?.type === 'project' && !tab
        ? [t`A rocket`, t`A shop front`, t`A briefcase`]
      : tab || !target || target.type === 'agent'
        ? [t`A friendly robot`, t`A life buoy`, t`A speech bubble`]
        : [t`An open book`, t`A stack of cards`, t`A light bulb`];
  const cards = drawn + coming || 3;
  const columns = Math.min(Math.max(cards, 3), 6);
  const units = draft?.svg ? unitsOf(draft.svg) : drawn ? null : '24 × 24';

  return (
    <div
      className="flex h-full flex-col gap-[18px] overflow-auto bg-background px-6 pb-5 pt-[18px] text-[13px] leading-[1.4] text-foreground"
      data-testid="icon-builder-page"
    >
      <h1 className="flex items-center gap-2 text-[17px] font-semibold">
        <span className="min-w-0 truncate">{!target ? t`New icon` : name && t`Icon for ${on}`}</span>
        {units && <span className="ms-auto shrink-0 text-xs font-normal tabular-nums text-muted-foreground">SVG · {units}</span>}
      </h1>

      <div className="space-y-2.5">
        <div
          role="radiogroup"
          aria-label={t`Icons`}
          className="grid gap-2.5"
          style={{
            gridTemplateColumns: `repeat(auto-fill, minmax(max(112px, calc((100% - ${(columns - 1) * 10}px) / ${columns})), 1fr))`,
          }}
        >
          {drafts.map((choice, i) => (
            <Card
              key={i}
              number={i + 1}
              small={columns > 3}
              draft={choice}
              chosen={i + 1 === number}
              files={files && i + 1 === number}
              onChoose={() => choose(i + 1)}
              onFiles={() => setFiles(true)}
              onFile={() => setFiles(false)}
            />
          ))}
          {Array.from({ length: drawn ? coming : 3 }, (_, i) => (
            <Empty key={`empty-${i}`} number={drawn + i + 1} small={columns > 3} drawing={!!coming} />
          ))}
        </div>
        {drawn || coming ? (
          <ChangeRow
            hint={draft?.icon ? t`Change it…` : t`Change it: rounder, no antennae…`}
            disabled={!!coming || !chat}
            onChange={(text) => ask(t`Change ${number}: ${text}`, 1)}
            onMore={() => ask(t`3 more`, 3)}
          />
        ) : (
          <div className="flex flex-wrap gap-2">
            {ideas.map((idea) => (
              <Button
                key={idea}
                variant="outline"
                className="text-[13px]"
                disabled={vibe.opening || (!chat && !vibe.available)}
                onClick={() => ask(idea, 3)}
                data-testid="icon-idea"
              >
                {idea}
              </Button>
            ))}
          </div>
        )}
      </div>

      <div className="flex flex-wrap gap-7">
        <section className="min-w-0 flex-[1_1_280px]">
          <h2 className={HEADING}>{draft || !target ? t`Real size` : t`Now, at real size`}</h2>
          <IconAtRealSize target={target} tab={tab} name={name} draft={draft} />
        </section>
        <section className="min-w-0 flex-[1.08_1_280px]" data-testid="icon-save">
          {isSaved ? (
            <>
              <h2 className={HEADING}>{savedIn ? t`Saved in ${savedIn}` : t`Already in Flowpad`}</h2>
              <div className="grid gap-1.5">
                <div role="status" className={cn(LINE, 'border-green-500/40 bg-green-500/10')} data-testid="icon-saved">
                  <Check className="size-4 shrink-0 text-green-500" aria-hidden />
                  {target ? t`It is on ${on}.` : t`You find it in every icon picker.`}
                </div>
                {saved.file && <PathLine shown={shownPath(saved.file, places)} />}
                <NameLine name={saved.icon} />
              </div>
              <div className="mt-3 flex flex-wrap gap-2">
                <Button variant="outline" className="text-[13px]" disabled={undo.isPending} onClick={() => undo.mutate(number)} data-testid="icon-undo">
                  <Undo2 aria-hidden />
                  {t`Undo`}
                </Button>
                {saved.file && dataContext.caps.osDialogs && (
                  <Button
                    variant="outline"
                    className="text-[13px]"
                    onClick={() => void new FSRef(saved.file, LOCAL_COMPUTE_NODE).open({ select: true })}
                    data-testid="icon-show-in-folder"
                  >
                    <Folder aria-hidden />
                    {t`Show in folder`}
                  </Button>
                )}
              </div>
            </>
          ) : draft?.icon ? (
            <>
              <h2 className={HEADING}>{t`Already in Flowpad`}</h2>
              <p className="text-[12.5px] text-muted-foreground">{t`Nothing to save.`}</p>
              <NameLine name={draft.icon} />
              {save.error && <NotSaved error={save.error} />}
              {target && (
                <SaveButton busy={save.isPending} onClick={() => save.mutate(undefined)}>
                  {t`Use on ${on}`}
                </SaveButton>
              )}
            </>
          ) : (
            <>
              <h2 className={HEADING}>{t`Save in`}</h2>
              <div role="radiogroup" aria-label={t`Save in`} className="grid gap-1.5">
                {places.map((p) => (
                  <button
                    key={p.to}
                    type="button"
                    role="radio"
                    aria-checked={p === place}
                    onClick={() => moveTo(p.to)}
                    data-testid={`icon-place-${p.to}`}
                    className={cn(
                      'flex h-9 items-center gap-2.5 rounded-lg border border-border px-3 text-start',
                      p === place && 'border-primary',
                    )}
                  >
                    <span
                      aria-hidden
                      className={cn('size-3.5 shrink-0 rounded-full border-[1.5px] border-muted-foreground', p === place && 'border-[4.5px] border-primary')}
                    />
                    <span className="truncate font-semibold">{nameOf(p.to, p.name)}</span>
                    <span className="ms-auto truncate text-[12.5px] text-muted-foreground">
                      {p.to === 'mine' ? t`Yours, in every project` : t`Everyone in the project`}
                    </span>
                  </button>
                ))}
                {place && <PathLine shown={place.shown} folder={!draft} />}
              </div>
              {save.error && <NotSaved error={save.error} />}
              {save.error && place?.to === 'project' && places.some((p) => p.to === 'mine') ? (
                <div className="mt-3 flex gap-2">
                  <Button variant="outline" className="text-[13px]" onClick={() => save.mutate(place.to)} data-testid="icon-save-again">
                    {t`Try again`}
                  </Button>
                  <Button className="flex-1 text-[13px]" onClick={() => save.mutate('mine')} data-testid="icon-save-mine">
                    {t`Save in My icons`}
                  </Button>
                </div>
              ) : (
                <SaveButton busy={save.isPending} disabled={!draft || !place} onClick={() => save.mutate(place?.to)}>
                  {!target ? t`Save` : t`Save and use on ${on}`}
                </SaveButton>
              )}
            </>
          )}
        </section>
      </div>
      {vibe.dialog}
    </div>
  );
}

/** The saved file as a person reads it: the way its place shows the files it gets. */
function shownPath(file: string, places: readonly { file: string; shown: string }[]): string {
  const folder = (path: string) => path.slice(0, Math.max(path.lastIndexOf('/'), path.lastIndexOf('\\')) + 1);
  const place = places.find((p) => folder(p.file) === folder(file));
  return place ? folder(place.shown) + file.slice(folder(file).length) : file;
}

/** The path, its file name in bold and on a line of its own when both do not fit. `folder`: only where it will be. */
function PathLine({ shown, folder = false }: { shown: string; folder?: boolean }) {
  const cut = Math.max(shown.lastIndexOf('/'), shown.lastIndexOf('\\')) + 1;
  return (
    <p className="mt-0.5 flex items-start gap-2 break-words font-mono text-xs leading-normal text-muted-foreground" data-testid="icon-path">
      <Folder className="mt-0.5 size-3.5 shrink-0" aria-hidden />
      <span dir="ltr" className="min-w-0 text-start">
        {shown.slice(0, cut)}
        <wbr />
        {!folder && <b className="inline-block font-semibold text-foreground">{shown.slice(cut)}</b>}
      </span>
    </p>
  );
}

/** The icon's name, as an icon picker or `flow tab icon` takes it, with a button that copies it. */
function NameLine({ name }: { name: string }) {
  const { t } = useLingui();
  if (!name) return null;
  return (
    <p className="mt-0.5 flex items-center gap-2 font-mono text-xs text-muted-foreground" data-testid="icon-name">
      <Tag className="size-3.5 shrink-0" aria-hidden />
      <b dir="ltr" className="min-w-0 break-all font-semibold text-foreground">
        {name}
      </b>
      <CopyButton value={name} title={t`Copy icon name`} testId="icon-name-copy" className="shrink-0 rounded p-1 hover:text-foreground" />
    </p>
  );
}

function SaveButton({ busy, disabled, onClick, children }: { busy: boolean; disabled?: boolean; onClick: () => void; children: ReactNode }) {
  return (
    <Button className="mt-3 w-full text-[13px] font-semibold" disabled={disabled || busy} onClick={onClick} data-testid="icon-save-button">
      {busy && <Loader2 className="animate-spin" aria-hidden />}
      <span className="truncate">{children}</span>
    </Button>
  );
}

function NotSaved({ error }: { error: Error }) {
  const { t } = useLingui();
  const why = errorMessage(error, t`Try again`);
  return (
    <div role="alert" className={cn(LINE, 'mt-2 border-red-500 bg-red-500/10')} data-testid="icon-not-saved">
      <CircleAlert className="size-4 shrink-0 text-red-500" aria-hidden />
      <span className="min-w-0 break-words">
        <Trans>Not saved. {why}</Trans>
      </span>
    </div>
  );
}

const CARD = 'relative flex min-w-0 flex-col items-center gap-2 rounded-[10px] border border-border px-1.5 pb-2.5 pt-3.5';

/** The 24 × 24 grid icons are drawn on. */
function Grid({ small, children }: { small: boolean; children?: ReactNode }) {
  const unit = small ? 4 : 5;
  return (
    <div
      className="pointer-events-none relative text-foreground"
      style={{
        width: unit * 24 + 1,
        height: unit * 24 + 1,
        backgroundImage:
          'linear-gradient(hsl(var(--foreground)/.07) 1px,transparent 1px),linear-gradient(90deg,hsl(var(--foreground)/.07) 1px,transparent 1px)',
        backgroundSize: `${unit * 2}px ${unit * 2}px`,
      }}
    >
      {children}
    </div>
  );
}

function Empty({ number, small, drawing }: { number: number; small: boolean; drawing: boolean }) {
  const { t } = useLingui();
  return (
    <div className={cn(CARD, !drawing && 'border-dashed')} data-testid={drawing ? 'icon-drawing' : 'icon-empty'}>
      <b className="absolute start-2.5 top-2 text-xs font-semibold text-muted-foreground">{number}</b>
      <Grid small={small}>
        {drawing && (
          <span
            className="absolute inset-[16%] rounded-[24%] border-foreground/10 motion-safe:animate-pulse"
            style={{ borderWidth: small ? 8 : 10 }}
          />
        )}
      </Grid>
      <span className="text-[12.5px] text-muted-foreground">{drawing ? t`Drawing…` : '\u00a0'}</span>
    </div>
  );
}

function Card({
  number,
  small,
  draft,
  chosen,
  files,
  onChoose,
  onFiles,
  onFile,
}: {
  number: number;
  small: boolean;
  draft: IconDraft;
  chosen: boolean;
  /** Its name has made room for the files it can be downloaded as. */
  files: boolean;
  onChoose: () => void;
  onFiles: () => void;
  onFile: () => void;
}) {
  const { t } = useLingui();
  const art = useRef<HTMLDivElement>(null);
  const download = (as: IconFile) =>
    void downloadIcon(draft, as, art.current)
      .then(onFile)
      .catch((error: unknown) => notify.error({ title: t`The icon could not be downloaded`, message: errorMessage(error, t`Try again`) }));
  return (
    <div
      className={cn(CARD, chosen ? 'border-primary bg-primary/[0.08] shadow-[inset_0_0_0_1px_hsl(var(--primary))]' : 'hover:bg-muted/40')}
      data-testid="icon-card"
      data-chosen={chosen}
    >
      {/* The whole card is the choice; the download buttons lie over it. */}
      <button
        type="button"
        role="radio"
        aria-checked={chosen}
        aria-label={`${number}: ${draft.name}`}
        title={draft.name}
        onClick={onChoose}
        className="absolute inset-0 rounded-[10px] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      />
      <b className="pointer-events-none absolute start-2.5 top-2 text-xs font-semibold text-muted-foreground">{number}</b>
      {chosen && (
        <span className="pointer-events-none absolute end-2 top-2 grid size-[18px] place-items-center rounded-full bg-primary text-white">
          <Check className="size-[11px]" strokeWidth={3} aria-hidden />
        </span>
      )}
      <Grid small={small}>
        <div ref={art} className={cn('grid size-full place-items-center', draft.icon && 'p-[19%]')}>
          <DraftIcon draft={draft} className="size-full" />
        </div>
      </Grid>
      {files ? (
        <span className="relative -mb-1 -mt-[3px] flex flex-wrap justify-center gap-0.5">
          {ICON_FILES.map((as) => (
            <button
              key={as}
              type="button"
              onClick={() => download(as)}
              data-testid={`icon-file-${as}`}
              className="h-6 rounded-md bg-muted px-1.5 text-[11.5px] font-semibold leading-none hover:bg-primary hover:text-white"
            >
              {as}
            </button>
          ))}
        </span>
      ) : (
        <span className={cn('pointer-events-none max-w-full truncate text-[12.5px] font-medium', chosen && (small ? 'pe-5' : 'px-6'))}>{draft.name}</span>
      )}
      {chosen && !files && (
        <button
          type="button"
          aria-label={t`Download`}
          title={t`Download`}
          onClick={onFiles}
          data-testid="icon-download"
          className="absolute bottom-[7px] end-1.5 grid size-6 place-items-center rounded-md text-muted-foreground hover:bg-muted hover:text-foreground"
        >
          <Download className="size-3.5" aria-hidden />
        </button>
      )}
    </div>
  );
}

function ChangeRow({
  hint,
  disabled,
  onChange,
  onMore,
}: {
  hint: string;
  disabled: boolean;
  onChange: (text: string) => void;
  onMore: () => void;
}) {
  const { t } = useLingui();
  const [text, setText] = useState('');
  return (
    <form
      className="flex items-center gap-2"
      onSubmit={(event) => {
        event.preventDefault();
        if (!text.trim() || disabled) return;
        onChange(text.trim());
        setText('');
      }}
    >
      <div
        className={cn(
          'flex h-9 min-w-0 flex-1 items-center rounded-lg border border-border pe-1 ps-3 focus-within:ring-1 focus-within:ring-ring',
          disabled && 'opacity-50',
        )}
      >
        <input
          value={text}
          onChange={(event) => setText(event.target.value)}
          placeholder={hint}
          aria-label={t`Change it`}
          disabled={disabled}
          data-testid="icon-change"
          className="min-w-0 flex-1 bg-transparent outline-none placeholder:text-muted-foreground"
        />
        <button
          type="submit"
          aria-label={t`Send`}
          disabled={disabled}
          data-testid="icon-change-send"
          className="grid size-7 shrink-0 place-items-center rounded-md bg-muted text-foreground hover:bg-muted/70"
        >
          <ArrowUp className="size-3.5" aria-hidden />
        </button>
      </div>
      <Button type="button" variant="outline" className="text-[13px]" disabled={disabled} onClick={onMore} data-testid="icon-more">
        <Plus aria-hidden />
        {t`3 more`}
      </Button>
    </form>
  );
}
