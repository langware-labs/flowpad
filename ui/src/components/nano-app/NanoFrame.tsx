import { forwardRef, useCallback, useImperativeHandle, useLayoutEffect, useMemo, useRef, useState } from 'react';
import {
  NANO_ERROR_MESSAGE,
  NANO_EVENT_MESSAGE,
  NANO_INPUT_MESSAGE,
  NANO_OPEN_MESSAGE,
  NANO_OUTPUT_MESSAGE,
  NANO_READY_MESSAGE,
  NANO_SAVE_MESSAGE,
  NANO_SIZE_MESSAGE,
  SKIN_PLEASE_MESSAGE,
  THEME_MESSAGE,
  type HostMessage,
  type NanoOpened,
  type NanoSlot,
} from '@sdk/apps/nano-protocol';
import { cn } from '@src/lib/utils';
import { PREVIEW_SANDBOX } from '@src/components/html-preview/sandbox';
import { lockedDocument } from './locked-document';
import { hostBrand, hostSkin, onHostSkin } from './skin';

/** A frame that fits its app grows with it up to this, then scrolls inside. An app keeps its own long lists shorter
 *  (the review table scrolls after about 8 rows), so this is the ceiling, not the usual height. */
export const NANO_BLOCK_MAX_HEIGHT = 800;

/** How an app is shown. `own`: an app of this computer at its address, which carries its state key and gives it the
 *  SDK. `locked`: any app's bytes, with scripts and nothing else — no key, no network, no Flowpad API. */
export type NanoSource = { mode: 'own'; src: string | undefined } | { mode: 'locked'; html: string };

export interface NanoFrameHandle {
  /** Tell the app something: it hears it with `app.on(name, …)`. */
  send(name: string, data: unknown): void;
}

export interface NanoFrameProps {
  source: NanoSource;
  /** The slot whose widget is shown, or several: the first the app declares. */
  slot: NanoOpened['slot'];
  /** `content`: as tall as the app says it is. `fill` (default): as tall as the place it is put in. */
  fit?: 'content' | 'fill';
  title: string;
  /** What a locked app opens on; an app of this computer reads it through its key. */
  opened?: Partial<Pick<NanoOpened, 'input' | 'saved'>>;
  /** With `fit: 'content'`: the height until the app says its own. */
  height?: number;
  testId?: string;
  className?: string;
  /** The app has loaded and hears `send` from here on. Said again each time its document loads again. */
  onReady?: () => void;
  /** The app asks for another slot of itself. */
  onOpen?: (slot: NanoSlot) => void;
  onSave?: (saved: unknown) => void;
  /** What the app said with `app.emit(name, data)`. It is the app's word: check it before using it. */
  onOutput?: (name: string, data: unknown) => void;
  /** The app's own script failed. */
  onError?: (message: string) => void;
  /** A message of a type this frame does not know. */
  onMessage?: (message: HostMessage) => void;
}

/**
 * The one frame every nano-app is shown in (`ts_sdk/src/apps/nano-protocol.ts` is what crosses it). It knows what an
 * app is and nothing about what the app is shown in: a message, a conversation, a page. Only this frame's own
 * document is listened to.
 */
export const NanoFrame = forwardRef<NanoFrameHandle, NanoFrameProps>(function NanoFrame(props, handle) {
  const { source, title, testId, className } = props;
  const fits = props.fit === 'content';
  const frame = useRef<HTMLIFrameElement>(null);
  const [height, setHeight] = useState(props.height ?? 0);
  const html = source.mode === 'locked' ? source.html : null;
  const locked = useMemo(() => (html === null ? undefined : lockedDocument(html)), [html]);
  // Read when a message arrives, so a new callback never re-subscribes the frame.
  const now = useRef(props);
  now.current = props;

  const post = useCallback((message: HostMessage) => frame.current?.contentWindow?.postMessage(message, '*'), []);
  useImperativeHandle(handle, () => ({ send: (name, data) => post({ type: NANO_EVENT_MESSAGE, name, data }) }), [post]);

  // Listening from the moment the frame is there: an app says it is ready once.
  useLayoutEffect(() => {
    const pushSkin = () => post({ type: THEME_MESSAGE, ...hostSkin(), ...hostBrand() });
    const onApp = (event: MessageEvent) => {
      if (!frame.current || event.source !== frame.current.contentWindow) return;
      const data = event.data as (HostMessage & Record<string, unknown>) | null;
      const { source, slot, opened, onReady, onOpen, onSave, onOutput, onError, onMessage } = now.current;
      switch (data?.type) {
        case undefined:
          return;
        case SKIN_PLEASE_MESSAGE:
          return pushSkin();
        case NANO_READY_MESSAGE:
          if (source.mode === 'locked')
            post({
              type: NANO_INPUT_MESSAGE,
              slot,
              input: opened?.input ?? null,
              saved: opened?.saved ?? null,
              skin: hostSkin(),
            });
          return onReady?.();
        case NANO_SIZE_MESSAGE:
          return void (typeof data.height === 'number' && setHeight(data.height));
        case NANO_OPEN_MESSAGE:
          return onOpen?.(data.slot as NanoSlot);
        case NANO_SAVE_MESSAGE:
          return onSave?.(data.saved);
        case NANO_OUTPUT_MESSAGE:
          return void (typeof data.name === 'string' && onOutput?.(data.name, data.data));
        case NANO_ERROR_MESSAGE:
          return onError?.(typeof data.message === 'string' ? data.message : '');
        default:
          return data && onMessage?.(data);
      }
    };
    window.addEventListener('message', onApp);
    const stopSkin = onHostSkin(pushSkin);
    return () => {
      window.removeEventListener('message', onApp);
      stopSkin();
    };
  }, [post]);

  return (
    <iframe
      ref={frame}
      {...(source.mode === 'locked' ? { srcDoc: locked } : { src: source.src })}
      title={title}
      // Locked: no same origin either, so the page reaches no cookie or storage of this person's.
      sandbox={source.mode === 'locked' ? 'allow-scripts' : PREVIEW_SANDBOX}
      data-testid={testId}
      className={cn('block w-full bg-background', !fits && 'h-full', className)}
      style={fits ? { height: Math.min(height, NANO_BLOCK_MAX_HEIGHT) } : undefined}
    />
  );
});
