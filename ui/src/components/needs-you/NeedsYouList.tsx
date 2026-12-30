import { type Dispatch, memo, type ReactNode, type SetStateAction, useEffect, useRef, useState } from 'react';
import { AlarmClock, ArrowLeft, Check, Maximize2, Pencil, Plus, type LucideIcon } from 'lucide-react';
import { useLingui } from '@lingui/react/macro';
import { ProjectIconChip } from '@src/components/project/ProjectIconChip';
import { IconButton } from '@src/components/agent-resources/parts';
import { Button } from '@src/components/ui/button';
import { Input } from '@src/components/ui/input';
import { NavBadge } from '@src/components/ui/nav-badge';
import { errorMessage } from '@src/lib/error-message';
import { cn } from '@src/lib/utils';
import type { NeedsYouAnswer, NeedsYouItem, NeedsYouKind } from './item';
import { LaterChoices } from './LaterChoices';
import { COMPACT } from './NeedsYouRemind';

/** What stands under an item: its answers, or what one of them asked for. */
type Mode = 'answers' | 'reply' | 'later';
/** The item under the pointer, or with the keyboard's focus. While something is written under it, it stays. */
type Active = { key: string; mode: Mode } | null;

/**
 * THE "needs you" list, one for sessions, messages, events and tasks: what it lists and how many, then one line
 * per item. Pressing an item opens the thing itself; the one under the pointer has its answers below it. It draws
 * `NeedsYouItem`s and knows nothing about what they are.
 */
export function NeedsYouList({
  kind,
  icon,
  items,
  urgent = false,
  onLeave,
  onExpand,
  onNew,
  clicked = false,
}: {
  kind: NeedsYouKind;
  icon: ReactNode;
  items: NeedsYouItem[];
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

  const [active, setActive] = useState<Active>(null);
  const writing = !!active && active.mode !== 'answers';
  // Where it was: once it is answered and gone, the one now in its place is under the pointer.
  const place = useRef(0);
  const at = items.findIndex((item) => item.key === active?.key);
  if (at >= 0) place.current = at;
  else if (active) {
    const next = items[Math.min(place.current, items.length - 1)];
    setActive(next ? { key: next.key, mode: 'answers' } : null);
  }

  return (
    <div
      ref={list}
      tabIndex={-1}
      className="flex min-h-0 w-[640px] max-w-full flex-col outline-none"
      data-testid="needs-you-menu"
      data-kind={kind}
      // What shows the list keeps it open meanwhile.
      data-writing={writing || undefined}
    >
      <div className="flex items-center gap-2 border-b px-3 py-2">
        <span className="flex w-8 shrink-0 items-center justify-center text-primary">{icon}</span>
        <span className="text-sm font-semibold text-foreground">{title}</span>
        <NavBadge count={items.length} urgent={urgent} className="static px-1" testId="needs-you-count" />
        <span className="ms-auto" />
        {onNew && <IconButton icon={Plus} label={t`New request`} onClick={leaveFor(onNew)} testId="needs-you-new" />}
        <IconButton icon={Maximize2} label={page} onClick={leaveFor(onExpand)} testId="needs-you-expand" />
      </div>
      <div
        className="min-h-0 flex-1 overflow-y-auto [&>:last-child]:border-b-0"
        onMouseLeave={() => !writing && setActive(null)}
      >
        {items.length === 0 && (
          <div
            className="px-3 py-4 text-center text-xs text-muted-foreground"
            data-testid="needs-you-empty"
          >{t`Nothing needs you`}</div>
        )}
        {items.map((item) => (
          <Item
            key={item.key}
            item={item}
            mode={item.key === active?.key ? active.mode : null}
            setActive={setActive}
            onLeave={onLeave}
          />
        ))}
      </div>
    </div>
  );
}

/**
 * One line: its mark, its project, its name, what it is about, and when. Pressing it opens the thing. Pointed at
 * (`mode`), it has its answers and Later / Dismiss below: one line of one height, so moving down the list never
 * moves the item out from under the pointer. Kept (`memo`): a list may have hundreds, and a move changes two.
 */
const Item = memo(function Item({
  item,
  mode,
  setActive,
  onLeave,
}: {
  item: NeedsYouItem;
  mode: Mode | null;
  setActive: Dispatch<SetStateAction<Active>>;
  onLeave: () => void;
}) {
  const { t } = useLingui();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const { key } = item;
  const onPoint = () =>
    setActive((now) => (now && (now.mode !== 'answers' || now.key === key) ? now : { key, mode: 'answers' }));
  const onMode = (next: Mode) => setActive((now) => (now?.key === key ? { key, mode: next } : now));
  const back = () => onMode('answers');
  const onOpen = () => {
    onLeave();
    item.open();
  };

  const run = async (work: () => Promise<unknown>) => {
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      await work();
      back();
    } catch (err) {
      setError(errorMessage(err, String(err)));
    } finally {
      setBusy(false);
    }
  };
  const { reply, later, dismiss } = item;
  const write = { label: t`Reply`, title: t`Write a reply` };
  // With nothing else to answer, writing is the answer.
  const answers: NeedsYouAnswer[] = reply && item.answers.length === 0 ? [write] : item.answers;

  return (
    <div
      className={cn('border-b border-border/40 px-3 text-sm', mode && 'bg-muted/40')}
      onMouseEnter={onPoint}
      onFocus={onPoint}
      data-testid="needs-you-item"
      data-key={item.key}
    >
      <div
        role="button"
        tabIndex={0}
        className="flex h-9 cursor-pointer items-center gap-2"
        onClick={onOpen}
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
        <span className="shrink-0 text-xs text-muted-foreground">{item.when}</span>
      </div>
      {mode && (
        <div className="flex h-8 items-center gap-2 pb-2 ps-10" data-testid="needs-you-toolbar">
          {mode === 'answers' ? (
            <>
              {answers.map((answer) => (
                <AnswerButton
                  key={answer.label}
                  answer={answer}
                  busy={busy}
                  onPress={() => (answer.run ? void run(answer.run) : onMode('reply'))}
                />
              ))}
              {reply && item.answers.length > 0 && (
                <Quiet
                  icon={Pencil}
                  {...write}
                  disabled={busy}
                  onClick={() => onMode('reply')}
                  testId="needs-you-reply"
                />
              )}
              <span className="ms-auto" />
              {later && (
                <Quiet
                  icon={AlarmClock}
                  label={t`Later`}
                  title={t`Remind me: off the list now, back at the time you pick`}
                  disabled={busy}
                  onClick={() => onMode('later')}
                  testId="needs-you-later"
                />
              )}
              {dismiss && (
                <Quiet
                  icon={Check}
                  label={t`Dismiss`}
                  title={t`Dismiss: take this off the list`}
                  disabled={busy}
                  onClick={() => void run(dismiss)}
                  testId="needs-you-dismiss"
                />
              )}
            </>
          ) : (
            <>
              {mode === 'reply' && reply && <ReplyBox busy={busy} onSend={(text) => void run(() => reply(text))} />}
              {mode === 'later' && later && <LaterChoices busy={busy} onPick={(at) => void run(() => later(at))} />}
              <button
                type="button"
                className="ms-auto shrink-0 rounded-md p-0.5 text-muted-foreground hover:text-foreground"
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
      {error && (
        <div
          className="mb-2 ms-10 rounded-md border border-destructive bg-destructive/10 px-2 py-1 text-xs text-foreground"
          data-testid="needs-you-error"
        >
          {error}
        </div>
      )}
    </div>
  );
});

function AnswerButton({ answer, busy, onPress }: { answer: NeedsYouAnswer; busy: boolean; onPress: () => void }) {
  return (
    <Button
      variant={answer.main ? 'default' : 'outline'}
      size="sm"
      className={cn(COMPACT, 'min-w-12 shrink')}
      title={answer.title ?? answer.label}
      disabled={busy}
      onClick={onPress}
      data-testid="needs-you-answer"
    >
      <span className="truncate">{answer.label}</span>
    </Button>
  );
}

/** Later, Dismiss, and Reply beside other answers: there, and not in the way. */
function Quiet({
  icon: Icon,
  label,
  title,
  disabled,
  onClick,
  testId,
}: {
  icon: LucideIcon;
  label: string;
  title: string;
  disabled: boolean;
  onClick: () => void;
  testId: string;
}) {
  return (
    <button
      type="button"
      className={cn(
        'flex h-6 shrink-0 items-center gap-1 rounded-md px-1.5 text-xs text-muted-foreground hover:bg-accent hover:text-foreground',
        disabled && 'opacity-50',
      )}
      title={title}
      disabled={disabled}
      onClick={onClick}
      data-testid={testId}
    >
      <Icon className="h-3.5 w-3.5" />
      {label}
    </button>
  );
}

function ReplyBox({ busy, onSend }: { busy: boolean; onSend: (text: string) => void }) {
  const { t } = useLingui();
  const [text, setText] = useState('');
  return (
    <form
      className="flex min-w-0 flex-1 items-center gap-2"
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
      <Button
        type="submit"
        size="sm"
        className={COMPACT}
        disabled={busy || !text.trim()}
        data-testid="needs-you-reply-send"
      >
        {t`Send`}
      </Button>
    </form>
  );
}
