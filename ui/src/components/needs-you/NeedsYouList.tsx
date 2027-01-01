import { type Dispatch, memo, type ReactNode, type SetStateAction, useEffect, useRef, useState } from 'react';
import { AlarmClock, ArrowLeft, Check, Ellipsis, type LucideIcon, Maximize2, Pencil, Plus } from 'lucide-react';
import { useLingui } from '@lingui/react/macro';
import { ProjectIconChip } from '@src/components/project/ProjectIconChip';
import { IconButton } from '@src/components/agent-resources/parts';
import { errorAt, placeOf } from '@src/components/errors/app-error';
import { ErrorCard } from '@src/components/errors/ErrorCard';
import { ErrorMark } from '@src/components/errors/ErrorChip';
import { triedError } from '@src/components/errors/errors-of';
import { useErrors } from '@src/components/errors/ErrorsProvider';
import { Input } from '@src/components/ui/input';
import { NavBadge } from '@src/components/ui/nav-badge';
import { errorMessage } from '@src/lib/error-message';
import { cn } from '@src/lib/utils';
import type { NeedsYouAnswer, NeedsYouItem, NeedsYouKind } from './item';
import { LaterChoices } from './LaterChoices';
import { ToneButton } from './ToneButton';

/** What an item shows: only that it is pointed at, then its answers, or what one of them asked for. */
type Mode = 'pointed' | 'answers' | 'more' | 'reply' | 'later' | 'error';
/** The item under the pointer, or with the keyboard's focus. */
type Active = { key: string; mode: Mode } | null;
/** Something is being picked, written or read in it: it stays, wherever the pointer goes. */
const isHeld = (active: Active) => !!active && active.mode !== 'pointed' && active.mode !== 'answers';

/** How long the pointer rests on an item before its answers show: a press on the way past always opens the thing. */
const REST_MS = 300;
/** The answers that fit beside an item's name; the rest are under "More". */
const MAX_ANSWERS = 3;
/** The items shown at first, and how many more each press of the last row brings. */
const ROWS_STEP = 10;
const NO_ITEMS: NeedsYouItem[] = [];
/** A line that is no item: it starts where the items' own words do. */
const QUIET_ROW =
  'flex h-9 w-full items-center pe-3 ps-[52px] text-xs text-muted-foreground hover:bg-muted/40 hover:text-foreground';

/**
 * THE "needs you" list, one for sessions, messages, events and tasks: what it lists and how many, then one line
 * per item. Pressing an item opens the thing itself; the one under the pointer has its answers at its end. It draws
 * `NeedsYouItem`s and knows nothing about what they are.
 */
export function NeedsYouList({
  kind,
  icon,
  items,
  waiting,
  urgent = false,
  onLeave,
  onExpand,
  onNew,
  clicked = false,
}: {
  kind: NeedsYouKind;
  icon: ReactNode;
  items: NeedsYouItem[];
  /** What waits for its reminder: under the list when asked for, and not counted. */
  waiting?: NeedsYouItem[];
  /** Something is going on right now: the count is red. */
  urgent?: boolean;
  /** Called before anything that leaves the list: it closes. */
  onLeave: () => void;
  /** Opens the full page. */
  onExpand: () => void;
  /** Tasks only: asks for something new. */
  onNew?: () => void;
  /** Opened by a click: keyboard focus moves into it. */
  clicked?: boolean;
}) {
  const { t } = useLingui();
  const title = {
    chats: t`Chats need you`,
    messages: t`Messages need you`,
    events: t`Events need you`,
    tasks: t`Tasks need you`,
  }[kind];
  const page = {
    chats: t`Open Chats`,
    messages: t`Open Stream Inbox`,
    events: t`Open Calendar`,
    tasks: t`Open My tasks`,
  }[kind];
  const leaveFor = (go: () => void) => () => {
    onLeave();
    go();
  };
  const list = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (clicked) list.current?.focus();
  }, [clicked]);

  return (
    <div
      ref={list}
      tabIndex={-1}
      className="flex min-h-0 w-[760px] max-w-full flex-col outline-none"
      data-testid="needs-you-menu"
      data-kind={kind}
    >
      <div className="flex items-center gap-2 border-b px-3 py-2">
        <span className="flex w-8 shrink-0 items-center justify-center text-primary">{icon}</span>
        <span className="text-sm font-semibold text-foreground">{title}</span>
        <NavBadge count={items.length} urgent={urgent} className="static px-1" testId="needs-you-count" />
        <span className="ms-auto" />
        {onNew && <IconButton icon={Plus} label={t`New request`} onClick={leaveFor(onNew)} testId="needs-you-new" />}
        <IconButton icon={Maximize2} label={page} onClick={leaveFor(onExpand)} testId="needs-you-expand" />
      </div>
      <NeedsYouRows items={items} waiting={waiting} onLeave={onLeave} />
    </div>
  );
}

/** The lines of the list, without its title: for a place that has one of its own (Calendar's "pending events"). */
export function NeedsYouRows({
  items,
  waiting = NO_ITEMS,
  currentKey,
  onLeave,
}: {
  items: NeedsYouItem[];
  waiting?: NeedsYouItem[];
  /** The item already open on the page. */
  currentKey?: string | null;
  onLeave: () => void;
}) {
  const { t } = useLingui();
  const [asked, setAsked] = useState(ROWS_STEP);
  const [waitingShown, setWaitingShown] = useState(false);
  const [active, setActive] = useState<Active>(null);
  const held = isHeld(active);
  useEffect(() => {
    if (active?.mode !== 'pointed') return;
    const timer = setTimeout(() => setActive({ key: active.key, mode: 'answers' }), REST_MS);
    return () => clearTimeout(timer);
  }, [active]);
  // Where it was: once it is answered and gone, the one now in its place is under the pointer.
  const place = useRef(0);
  const all = waitingShown ? [...items, ...waiting] : items;
  const at = all.findIndex((item) => item.key === active?.key);
  if (at >= 0) place.current = at;
  else if (active) {
    const next = all[Math.min(place.current, all.length - 1)];
    setActive(next ? { key: next.key, mode: 'answers' } : null);
  }
  // New items push the others down: the active one stays drawn, with what is written in it.
  const shown = Math.max(asked, at < items.length ? at + 1 : 0);
  const hidden = items.length - shown;
  const line = (item: NeedsYouItem) => (
    <Item
      key={item.key}
      item={item}
      current={item.key === currentKey}
      mode={item.key === active?.key ? active.mode : null}
      setActive={setActive}
      onLeave={onLeave}
    />
  );

  return (
    <div
      className="min-h-0 flex-1 overflow-y-auto [&>:last-child]:border-b-0"
      onMouseLeave={() => !held && setActive(null)}
      // What shows the list keeps it open meanwhile.
      data-writing={held || undefined}
    >
      {items.length === 0 && (
        <div
          className="px-3 py-4 text-center text-xs text-muted-foreground"
          data-testid="needs-you-empty"
        >{t`Nothing needs you`}</div>
      )}
      {items.slice(0, shown).map(line)}
      {hidden > 0 && (
        <button
          type="button"
          className={QUIET_ROW}
          onClick={() => setAsked(shown + ROWS_STEP)}
          data-testid="needs-you-show-more"
        >
          {t`${hidden} more`}
        </button>
      )}
      {waiting.length > 0 && (
        <button
          type="button"
          className={QUIET_ROW}
          title={t`They come back at the time you picked`}
          aria-expanded={waitingShown}
          onClick={() => setWaitingShown(!waitingShown)}
          data-testid="needs-you-waiting"
        >
          {t`${waiting.length} waiting`}
        </button>
      )}
      {waitingShown && waiting.map(line)}
    </div>
  );
}

/**
 * One line: its mark, its project, its name, what it is about, and when. Pressing it opens the thing. Pointed at
 * (`mode`), its answers and Later / Dismiss take the end of that same line, so pointing never moves a line. One whose
 * answer did not go through says so there, in place of the answers, and opens why under the line. Kept (`memo`): a move
 * changes two of them.
 */
const Item = memo(function Item({
  item,
  current,
  mode,
  setActive,
  onLeave,
}: {
  item: NeedsYouItem;
  current: boolean;
  mode: Mode | null;
  setActive: Dispatch<SetStateAction<Active>>;
  onLeave: () => void;
}) {
  const { t } = useLingui();
  const [busy, setBusy] = useState(false);
  const { errors, tell } = useErrors();
  const { key, reply, later, dismiss } = item;
  const problem = item.problem ?? errorAt(errors, placeOf.tried(key));
  const show = (next: 'pointed' | 'answers') =>
    setActive((now) => (isHeld(now) || (now?.key === key && now.mode !== 'pointed') ? now : { key, mode: next }));
  const onMode = (next: Mode) => setActive((now) => (now?.key === key ? { key, mode: next } : now));
  const back = () => onMode('answers');
  const fixed = mode === 'error' && !problem;
  useEffect(() => {
    if (fixed) setActive((now) => (now?.key === key ? { key, mode: 'answers' } : now));
  }, [fixed, key, setActive]);
  const onOpen = () => {
    onLeave();
    item.seen?.();
    item.open();
  };

  /** `what`: the answer it sends, as the person knows it. */
  const run = async (work: () => Promise<unknown>, what?: string) => {
    if (busy) return;
    setBusy(true);
    try {
      await work();
    } catch (err) {
      tell(triedError(key, { name: item.name, what, text: errorMessage(err, String(err)), work }));
    } finally {
      back();
      setBusy(false);
    }
  };
  const answerButton = (answer: NeedsYouAnswer) => (
    <ToneButton
      key={answer.label}
      tone="action"
      className="min-w-12 max-w-28"
      title={answer.title ?? answer.label}
      disabled={busy}
      onClick={() => (answer.run ? void run(answer.run, answer.label) : onMode('reply'))}
      data-testid="needs-you-answer"
    >
      <span className="truncate">{answer.label}</span>
    </ToneButton>
  );
  const iconButton = (
    testId: string,
    Icon: LucideIcon,
    label: string,
    title: string,
    onClick: () => void,
    tone: 'plain' | 'dismiss' = 'plain',
  ) => (
    <ToneButton
      tone={tone}
      className="w-6 px-0"
      title={title}
      aria-label={label}
      disabled={busy}
      onClick={onClick}
      data-testid={testId}
    >
      <Icon />
    </ToneButton>
  );

  return (
    <div
      className={cn('border-b border-border/40 px-3 text-sm', current && 'bg-primary/10', mode && 'bg-muted/40')}
      onMouseEnter={() => show('pointed')}
      // The keyboard passes over nothing by accident: no wait.
      onFocus={() => show('answers')}
      data-testid="needs-you-item"
      data-key={key}
    >
      {/* The press is the whole line's: one that began before the answers showed still opens the thing. */}
      <div className="flex h-9 cursor-pointer items-center gap-2" onClick={onOpen}>
        <div
          role="button"
          tabIndex={0}
          className="flex h-full min-w-0 flex-1 items-center gap-2 overflow-hidden"
          // A press is not the keyboard's focus: it does not bring the answers.
          onMouseDown={(e) => e.preventDefault()}
          onKeyDown={(e) => {
            if (e.key !== 'Enter' && e.key !== ' ') return;
            e.preventDefault();
            onOpen();
          }}
          data-testid="needs-you-open"
        >
          <span className="flex w-8 shrink-0 items-center justify-center">{item.mark}</span>
          {item.projectId && <ProjectIconChip projectId={item.projectId} className="h-5 shrink-0" />}
          <span className="min-w-0 flex-1 truncate" title={item.line}>
            <span dir="auto" className="font-medium text-foreground">
              {item.name}
            </span>
            {item.line && (
              <>
                <span className="mx-1 text-muted-foreground">—</span>
                <span dir="auto" className="text-muted-foreground" data-testid="needs-you-line">
                  {item.line}
                </span>
              </>
            )}
          </span>
        </div>
        {(!mode || mode === 'pointed') && <span className="shrink-0 text-xs text-muted-foreground">{item.when}</span>}
        {/* Its chip and what is beside it stay where they are when the line is pointed at. */}
        {(problem || (mode && mode !== 'pointed')) && (
          <div
            className="flex h-full shrink-0 cursor-default items-center gap-1.5"
            onClick={(e) => e.stopPropagation()}
            data-testid="needs-you-toolbar"
          >
            {!mode || mode === 'pointed' || mode === 'answers' || mode === 'error' ? (
              <>
                {problem ? (
                  <ErrorMark
                    error={problem.error}
                    aria-expanded={mode === 'error'}
                    onClick={() => setActive({ key, mode: mode === 'error' ? 'answers' : 'error' })}
                  >
                    {problem.words}
                  </ErrorMark>
                ) : (
                  <>
                    {item.answers.slice(0, MAX_ANSWERS).map(answerButton)}
                    {item.answers.length > MAX_ANSWERS &&
                      iconButton('needs-you-more', Ellipsis, t`More`, t`More`, () => onMode('more'))}
                    {reply && iconButton('needs-you-reply', Pencil, t`Reply`, t`Write a reply`, () => onMode('reply'))}
                  </>
                )}
                {later &&
                  iconButton(
                    'needs-you-later',
                    AlarmClock,
                    t`Later`,
                    t`Remind me: off the list now, back at the time you pick`,
                    () => onMode('later'),
                  )}
                {dismiss &&
                  iconButton(
                    'needs-you-dismiss',
                    Check,
                    t`Dismiss`,
                    t`Dismiss: take this off the list`,
                    () => void run(dismiss),
                    'dismiss',
                  )}
              </>
            ) : (
              <>
                {mode === 'more' && item.answers.slice(MAX_ANSWERS).map(answerButton)}
                {mode === 'reply' && reply && (
                  <ReplyBox busy={busy} onSend={(text) => void run(() => reply(text), t`Reply`)} />
                )}
                {mode === 'later' && later && (
                  <LaterChoices busy={busy} before={item.laterBefore} onPick={(at) => void run(() => later(at))} />
                )}
                <button
                  type="button"
                  className="shrink-0 rounded-md p-0.5 text-muted-foreground hover:text-foreground"
                  title={t`Back`}
                  aria-label={t`Back`}
                  onClick={back}
                  data-testid="needs-you-back"
                >
                  <ArrowLeft className="h-3.5 w-3.5 rtl:-scale-x-100" />
                </button>
              </>
            )}
          </div>
        )}
      </div>
      {problem && mode === 'error' && (
        <div className="mx-3 mb-3 mt-1 rounded-md border bg-popover p-3 text-popover-foreground">
          <ErrorCard error={problem.error} onLeave={onLeave} />
        </div>
      )}
    </div>
  );
});

function ReplyBox({ busy, onSend }: { busy: boolean; onSend: (text: string) => void }) {
  const { t } = useLingui();
  const [text, setText] = useState('');
  return (
    <form
      className="flex w-96 items-center gap-1.5"
      onSubmit={(e) => {
        e.preventDefault();
        if (text.trim()) onSend(text.trim());
      }}
    >
      <Input
        autoFocus
        dir="auto"
        className="h-6 min-w-0 flex-1 px-2 text-xs md:text-xs"
        placeholder={t`Reply…`}
        value={text}
        onChange={(e) => setText(e.target.value)}
        data-testid="needs-you-reply-input"
      />
      <ToneButton tone="action" type="submit" disabled={busy || !text.trim()} data-testid="needs-you-reply-send">
        {t`Send`}
      </ToneButton>
    </form>
  );
}
