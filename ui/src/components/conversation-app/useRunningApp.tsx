import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react';
import type { WebApp } from '@sdk';
import type { AppAction } from '@sdk/apps/conversation-app';
import type { Conversation } from '@sdk/entities/conversation';
import type { FlowMessage } from '@sdk/entities/flow-message';
import { deepEqual } from '@sdk/utils/deep-equal';
import { useEntity } from '@src/hooks/entity-hooks';
import { useNavigationActions } from '@src/navigation/useDockNavigation';
import { useFocusedFor } from '@src/lib/focused-for';
import { runAction } from './actions';
import { activeAppOf, pageOf } from './active-app';
import { ConversationAppFrame, type ConversationAppFrameProps, type ConversationAppHandle } from './ConversationAppFrame';
import type { Viewer } from './feed';
import { offered } from './offered';
import { ProposedReply } from './ProposedReply';
import type { Shown } from './shown';

export interface RunningAppInput {
  conversation: Conversation | null | undefined;
  messages: readonly FlowMessage[];
  /** The message the person is on; without one they are on the newest. */
  selected?: string | null;
  viewer: Viewer;
  showMessage: (id: string) => void;
  /** The app asks for its full page. */
  onOpenPage: () => void;
  /** Where the app came up by itself: it shows no message, no page and no answer of its own until the person pressed one
   *  of its buttons here. */
  movesAfterPress?: boolean;
}

export interface RunningApp {
  /** Which app it is; null: a plain conversation. */
  key: string | null;
  /** The web app it is; null for one that comes with Flowpad, and with no app. */
  webApp: string | null;
  /** What the app shows now; null: nothing (no app, not loaded yet, or it stopped), so a host draws nothing of it. */
  shown: Shown | null;
  /** The last thing it said, also once it stopped. */
  said: Shown | null;
  stopped: boolean;
  /** Start it again after it stopped. */
  restart: () => void;
  /** Do what one of its buttons says. Throws what Flowpad refused; what the app itself fails at is `failure`. */
  press: (action: AppAction, text: string, messageId?: string) => Promise<void>;
  failure: string | null;
  /** An answer it proposed, with the person's own Send. */
  reply: ReactNode;
  /** One of its slots in a frame. A host mounts exactly one that `speaks`: the one Flowpad hears `show` from and
   *  sends presses to. The others are only looked at. */
  frame: (slot: ConversationAppFrameProps['slot'], how?: FrameOptions) => ReactNode;
}

interface FrameOptions extends Pick<ConversationAppFrameProps, 'fit' | 'selected' | 'onSaved'> {
  speaks?: boolean;
  /** Another number opens the app again in this frame: what it kept since is news to it. */
  opening?: number;
}

const NOTHING = { html: null, said: null, stopped: false, failure: null, proposed: null };

/** The app a conversation is shown through (`active-app.ts` says which one), running. It draws nothing and knows no
 *  screen: its host asks for a `frame` per slot and draws the buttons it shows. */
export function useRunningApp(input: RunningAppInput): RunningApp {
  const { conversation, messages, selected, viewer, movesAfterPress = false } = input;
  const pressed = useRef(false);
  const mayMove = () => !movesAfterPress || pressed.current;
  const showMessage = (id: string) => mayMove() && input.showMessage(id);
  const onOpenPage = () => mayMove() && input.onOpenPage();
  const navigation = useNavigationActions();
  const found = activeAppOf(conversation, messages);
  const focusedFor = useFocusedFor(!!found && !found.webApp);
  const { data: webApp = null } = useEntity<WebApp>(found?.webApp ?? null, { watch: true });
  // One that is not on this computer (not installed yet, or removed) draws nothing: the conversation is a plain one.
  const here = found && (!found.webApp || !!webApp?.pagePath) ? found : null;
  const key = here?.key ?? null;
  // eslint-disable-next-line react-hooks/exhaustive-deps -- `here` is made anew each render; its key is which app it is
  const app = useMemo(() => here, [key]);
  const [attempt, setAttempt] = useState(0);
  const [state, setState] = useState<{
    html: string | null;
    said: Shown | null;
    stopped: boolean;
    failure: string | null;
    proposed: string | null;
  }>(NOTHING);
  const say = (next: Partial<typeof state>) => setState((held) => ({ ...held, ...next }));
  const stop = (why: unknown) => {
    console.error(`[conversation app ${key}]`, why);
    say({ stopped: true });
  };

  useEffect(() => {
    setState(NOTHING);
    if (!app) return;
    let current = true;
    pageOf(app, webApp).then(
      (html) => current && say({ html }),
      (error) => current && stop(error),
    );
    return () => void (current = false);
    // eslint-disable-next-line react-hooks/exhaustive-deps -- `say` and `stop` only write the state; `webApp` is `app`'s row
  }, [app, attempt]);

  const run = (name: string, args: Record<string, unknown>, pressed: boolean) => {
    const context = {
      conversation: conversation!,
      showMessage,
      navigation,
      focusedFor,
      message: (id: unknown) => {
        const message = messages.find((m) => m.id === id);
        if (!message) throw new Error('No such message in this conversation');
        return message;
      },
    };
    return runAction({ shipped: !!app && !app.webApp, pressed }, context, name, args);
  };
  const speaking = useRef<ConversationAppHandle>(null);
  const press = async (action: AppAction, text: string, messageId?: string) => {
    pressed.current = true;
    say({ failure: null });
    if (action.act) await run(action.act.name, { ...action.act.args, text }, true);
    speaking.current?.press({ id: action.id, messageId, text });
  };
  // An app says all it shows each time, also when nothing moved: only what is new draws its host again.
  const onShown = (said: Shown) =>
    setState((held) => (!held.stopped && deepEqual(held.said, said) ? held : { ...held, said, stopped: false }));

  const { said, stopped } = state;
  const endedAt = conversation?.ended_at;
  // A stopped app shows nothing of its own, so what it is shown in is whole again.
  const shown = useMemo((): Shown | null => {
    if (!said || stopped) return null;
    const now = <W extends { buttons: AppAction[] }>(widget: W) => ({ ...widget, buttons: offered(widget.buttons, !!endedAt, messages, viewer.selfIds) });
    return {
      ...said,
      toolbar: said.toolbar && now({ buttons: said.toolbar }).buttons,
      actions: Object.fromEntries(Object.entries(said.actions).map(([id, widget]) => [id, now(widget)])),
      notification: said.notification && now(said.notification),
    };
  }, [said, stopped, endedAt, messages, viewer]);

  return {
    key,
    webApp: found?.webApp?.toString() ?? null,
    shown,
    said,
    stopped,
    restart: () => setAttempt((n) => n + 1),
    press,
    failure: state.failure,
    reply: state.proposed && mayMove() && conversation?.id && (
      <ProposedReply text={state.proposed} conversationId={conversation.id} onDone={() => say({ proposed: null })} />
    ),
    frame: (slot, { speaks = false, opening = 0, ...how } = {}) =>
      app && conversation && state.html !== null ? (
        <ConversationAppFrame
          ref={speaks ? speaking : undefined}
          key={`${app.key}:${attempt}:${opening}`}
          app={app}
          html={state.html}
          slot={slot}
          conversation={conversation}
          messages={messages}
          selected={selected}
          viewer={viewer}
          onShown={speaks ? onShown : undefined}
          onReply={(proposed) => say({ proposed })}
          onOpenPage={onOpenPage}
          onCall={(name, args) => run(name, args, false)}
          onActionFailed={(failure) => say({ failure })}
          onStopped={stop}
          {...how}
        />
      ) : null,
  };
}
