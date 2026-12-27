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
  /** The slot that is mounted: the one asked for, or `page` when the file does not declare it. */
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

/** Mount the asked-for slot: its template's content takes the place of the template, the page hides. */
export function mountSlot(asked: string | null): NanoSlot {
  const framed = asked === 'block' || asked === 'panel' ? asked : null;
  const template = framed && document.querySelector<HTMLTemplateElement>(`template[data-slot="${framed}"]`);
  const slot: NanoSlot = framed && template ? framed : 'page';
  if (template) {
    const mounted = document.createElement('div');
    mounted.dataset.slotMounted = slot;
    mounted.append(template.content.cloneNode(true));
    template.replaceWith(mounted);
    document.querySelectorAll<HTMLElement>('[data-slot="page"]').forEach((el) => (el.hidden = true));
  }
  document.documentElement.dataset.slot = slot;
  return slot;
}

/** Tell the host the content's height now and whenever it changes. */
function reportSize(): void {
  let last = -1;
  const say = () => {
    // The body's own box with its margins, not the document's scroll height: that one never goes below the
    // frame's current height, so a frame that grew (a taller tab) could not shrink again.
    const margins = getComputedStyle(document.body);
    const height = Math.ceil(
      document.body.getBoundingClientRect().height + (parseFloat(margins.marginTop) || 0) + (parseFloat(margins.marginBottom) || 0),
    );
    if (height !== last) postToHost({ type: NANO_SIZE_MESSAGE, height: (last = height) });
  };
  new ResizeObserver(say).observe(document.body);
  say();
}

/** The app its script holds, once its slot is mounted and its opener answered. */
export function nanoApp(opened: Pick<NanoApp, 'slot' | 'input' | 'saved' | 'save'>): NanoApp {
  if (hasHost() && opened.slot === 'block') reportSize();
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
