/**
 * The part of a nano-app every opener shares: the slot mounted, the height reported, events in and output out.
 * What it opens on and where it saves come from the opener: `nano.ts` (this computer's own app, with the SDK and
 * a state key) or `guest.ts` (a locked app, handed everything by its host).
 */
import {
  hasHost,
  NANO_EVENT_MESSAGE,
  NANO_OPEN_MESSAGE,
  NANO_OUTPUT_MESSAGE,
  NANO_SIZE_MESSAGE,
  onHostMessage,
  postToHost,
  type NanoSlot,
} from './nano-protocol';

export interface NanoApp {
  /** The slot that is mounted: the one asked for, or `page` when the file declares none of those. */
  slot: NanoSlot;
  /** The value the app was opened on: its kind and its fields. Null when its opener had none. */
  input: { kind: string; value: Record<string, unknown> } | null;
  /** What the app saved on an earlier visit (`save`), or null. */
  saved: unknown;
  /** Keep `data` (plain JSON) for the next visit, in any slot. */
  save(data: unknown): Promise<void>;
  /** Ask the host to show another slot of this app. Nothing happens without a host. */
  open(slot: NanoSlot): void;
  /** Hear what the host says under `name`. Returns the function that stops listening. */
  on(name: string, handler: (data: unknown) => void): () => void;
  /** Tell the host something under `name` (plain JSON). What it means is the host's to decide. */
  emit(name: string, data?: unknown): void;
}

/**
 * Mount the widget of the first asked-for slot the file declares (`notification,block`), else its page: the template's
 * content takes the place of the template, the page hides.
 */
export function mountSlot(asked: NanoSlot | readonly NanoSlot[] | null): NanoSlot {
  const names = [...(typeof asked === 'string' ? asked.split(',') : (asked ?? [])), 'page'];
  const templates = [...document.querySelectorAll<HTMLTemplateElement>('template[data-slot]')];
  const template = names.map((name) => templates.find((one) => one.dataset.slot === name)).find(Boolean);
  const slot = template?.dataset.slot ?? 'page';
  if (template) {
    const mounted = document.createElement('div');
    mounted.dataset.slotMounted = slot;
    mounted.append(template.content.cloneNode(true));
    // A template before any `<body>` tag was parsed into the head, where nothing is drawn.
    if (document.body.contains(template)) template.replaceWith(mounted);
    else document.body.prepend(mounted);
    if (slot !== 'page') document.querySelectorAll<HTMLElement>('body [data-slot="page"]').forEach((el) => (el.hidden = true));
  }
  document.documentElement.dataset.slot = slot;
  return slot;
}

/**
 * How tall the content is. Measured with the document let go of the frame's height, which it otherwise takes (a file
 * with no doctype, `height: 100%`), so that a frame that grew can shrink again.
 */
function contentHeight(): number {
  const boxes = [document.documentElement, document.body];
  const were = boxes.map((el) => el.style.height);
  boxes.forEach((el) => (el.style.height = 'max-content'));
  const own = Math.ceil(document.documentElement.getBoundingClientRect().height);
  const { scrollHeight, clientHeight } = document.scrollingElement ?? document.documentElement;
  boxes.forEach((el, i) => (el.style.height = were[i]));
  return scrollHeight > clientHeight ? Math.max(own, scrollHeight) : own;
}

/** Tell the host the content's height now and whenever it changes. Whether its frame follows is the host's to say. */
function reportSize(): void {
  let last = -1;
  const say = () => {
    const height = contentHeight();
    if (height !== last) postToHost({ type: NANO_SIZE_MESSAGE, height: (last = height) });
  };
  const sizes = new ResizeObserver(say);
  // What is in the body too: a body that takes the frame's height does not change with it.
  for (const el of [document.body, ...document.body.children]) sizes.observe(el);
  say();
}

/** The app its script holds, once its slot is mounted and its opener answered. */
export function nanoApp(opened: Pick<NanoApp, 'slot' | 'input' | 'saved' | 'save'>): NanoApp {
  if (hasHost()) reportSize();
  return {
    ...opened,
    open: (slot) => postToHost({ type: NANO_OPEN_MESSAGE, slot }),
    on: (name, handler) =>
      onHostMessage<{ type: string; name?: unknown; data?: unknown }>(NANO_EVENT_MESSAGE, (event) => {
        if (event.name === name) handler(event.data);
      }),
    emit: (name, data) => postToHost({ type: NANO_OUTPUT_MESSAGE, name, data }),
  };
}
