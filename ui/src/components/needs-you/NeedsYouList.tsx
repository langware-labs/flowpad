import { type ReactNode, useEffect, useRef, useState } from 'react';
import { AlarmClock, ArrowLeft, Check, Maximize2, Pencil, Plus, type LucideIcon } from 'lucide-react';
import { useLingui } from '@lingui/react/macro';
import { ProjectChip } from '@src/components/project/ProjectChip';
import { IconButton } from '@src/components/agent-resources/parts';
import { Button } from '@src/components/ui/button';
import { Input } from '@src/components/ui/input';
import { NavBadge } from '@src/components/ui/nav-badge';
import { errorMessage } from '@src/lib/error-message';
import { cn } from '@src/lib/utils';
import type { NeedsYouAnswer, NeedsYouItem, NeedsYouKind } from './item';
import { LaterChoices } from './LaterChoices';
import { COMPACT } from './NeedsYouRemind';

/**
 * THE "needs you" list, one for sessions, messages, events and tasks: what it lists and how many, then one line
 * per item. One item is open, with its answers; pressing another opens that one, and when the open one is
 * answered the next one opens. It draws `NeedsYouItem`s and knows nothing about what they are.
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

  const [picked, pick] = useState<string | null>(null);
  // Where the open item was: once it is gone, the one now in its place opens.
  const place = useRef(0);
  const at = items.findIndex((item) => item.key === picked);
  if (at >= 0) place.current = at;
  const open = at >= 0 ? at : Math.min(place.current, items.length - 1);

  return (
    <div
      ref={list}
      tabIndex={-1}
      className="flex min-h-0 w-[640px] max-w-full flex-col outline-none"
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
      <div className="min-h-0 flex-1 overflow-y-auto [&>:last-child]:border-b-0">
        {items.length === 0 && (
          <div
            className="px-3 py-4 text-center text-xs text-muted-foreground"
            data-testid="needs-you-empty"
          >{t`Nothing needs you`}</div>
        )}
        {items.map((item, index) =>
          index === open ? (
            <OpenItem key={item.key} item={item} onOpen={leaveFor(item.open)} />
          ) : (
            <ClosedItem key={item.key} item={item} onOpen={() => pick(item.key)} />
          ),
        )}
      </div>
    </div>
  );
}

/** What both looks of an item share: its mark and its project, before the name. */
function Lead({ item }: { item: NeedsYouItem }) {
  return (
    <>
      <span className="flex w-8 shrink-0 items-center justify-center">{item.mark}</span>
      <ProjectChip projectId={item.projectId} className="h-5 shrink-0 px-1.5" />
    </>
  );
}

const When = ({ item }: { item: NeedsYouItem }) => (
  <span className="shrink-0 text-xs text-muted-foreground">{item.when}</span>
);

/** One line: its mark, its project, its name, what it is about, and when. */
function ClosedItem({ item, onOpen }: { item: NeedsYouItem; onOpen: () => void }) {
  return (
    <div
      role="button"
      tabIndex={0}
      onClick={onOpen}
      onKeyDown={(e) => {
        if (e.key !== 'Enter' && e.key !== ' ') return;
        e.preventDefault();
        onOpen();
      }}
      className="flex h-9 cursor-pointer items-center gap-2 border-b border-border/40 px-3 text-sm transition-colors hover:bg-accent/40"
      data-testid="needs-you-item"
      data-key={item.key}
    >
      <Lead item={item} />
      <span className="min-w-0 flex-1 truncate">
        <span dir="auto" className="font-medium text-foreground">
          {item.name}
        </span>
        {item.line && (
          <>
            <span className="mx-1 text-muted-foreground">—</span>
            <span dir="auto" className="text-muted-foreground">
              {item.line}
            </span>
          </>
        )}
      </span>
      <When item={item} />
    </div>
  );
}

/** The open item: the whole line to decide on, its answers, and Later / Dismiss. */
function OpenItem({ item, onOpen }: { item: NeedsYouItem; onOpen: () => void }) {
  const { t } = useLingui();
  /** What stands in place of the answers. */
  const [mode, setMode] = useState<'answers' | 'reply' | 'later'>('answers');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const back = () => setMode('answers');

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
      className="border-b border-border/40 bg-muted/40 px-3 py-2 text-sm"
      data-testid="needs-you-item"
      data-open="true"
      data-key={item.key}
    >
      <div className="flex items-center gap-2">
        <Lead item={item} />
        <button
          type="button"
          className="min-w-0 flex-1 truncate text-start font-medium text-foreground hover:underline"
          title={item.openTitle}
          onClick={onOpen}
          data-testid="needs-you-open"
        >
          <span dir="auto">{item.name}</span>
        </button>
        <When item={item} />
      </div>
      <div className="ps-10">
        {item.line && (
          <div
            className="mt-1 line-clamp-6 whitespace-pre-line break-words text-foreground"
            data-testid="needs-you-line"
          >
            <span dir="auto">{item.line}</span>
          </div>
        )}
        <div className="mt-1.5 flex flex-wrap items-center gap-2">
          {mode === 'reply' && reply ? (
            <ReplyBox busy={busy} onSend={(text) => void run(() => reply(text))} />
          ) : mode === 'later' && later ? (
            <LaterChoices busy={busy} onPick={(at) => void run(() => later(at))} />
          ) : (
            <>
              {answers.map((answer) => (
                <AnswerButton
                  key={answer.label}
                  answer={answer}
                  busy={busy}
                  onPress={() => (answer.run ? void run(answer.run) : setMode('reply'))}
                />
              ))}
              {reply && item.answers.length > 0 && (
                <Quiet
                  icon={Pencil}
                  {...write}
                  disabled={busy}
                  onClick={() => setMode('reply')}
                  testId="needs-you-reply"
                />
              )}
            </>
          )}
          {mode === 'answers' ? (
            <>
              <span className="ms-auto" />
              {later && (
                <Quiet
                  icon={AlarmClock}
                  label={t`Later`}
                  title={t`Remind me: off the list now, back at the time you pick`}
                  disabled={busy}
                  onClick={() => setMode('later')}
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
          )}
        </div>
        {error && (
          <div
            className="mt-1.5 rounded-md border border-destructive bg-destructive/10 px-2 py-1 text-xs text-foreground"
            data-testid="needs-you-error"
          >
            {error}
          </div>
        )}
      </div>
    </div>
  );
}

function AnswerButton({ answer, busy, onPress }: { answer: NeedsYouAnswer; busy: boolean; onPress: () => void }) {
  return (
    <Button
      variant={answer.main ? 'default' : 'outline'}
      size="sm"
      className={COMPACT}
      title={answer.title}
      disabled={busy}
      onClick={onPress}
      data-testid="needs-you-answer"
    >
      {answer.label}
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
