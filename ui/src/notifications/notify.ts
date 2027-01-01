import { toast as sonnerToast } from 'sonner';
import type { NotificationData, NotificationInput, NotificationLevel } from './types';
import { errorMessage } from '@src/lib/error-message';
import { detailFromRecentCall, errorDetailFrom } from './error-detail';
import { useAlertStore } from './alerts-store';
import { useBadgeStore } from './store';
import { renderToast } from './NotificationOutlet';
import { useToastStackStore } from './toast-stack-store';
import { settleAsk } from './pending-asks';
import { useCenterStore } from './center-store';

/**
 * The single notification dispatcher for the whole UI.
 *
 *   notify({ level, title, ... })           // raw
 *   notify.error({ title, message })         // level convenience
 *   notify.busy({ title })                   // spinner, sticky
 *   notify.dismiss(id)
 *
 * `id` dedupes: a second emit with the same id REPLACES the live toast / badge
 * instead of stacking. When omitted it is derived from level + title so trivial
 * call sites need no id (mirrors the old `TOAST_LIMIT = 1` title-collapse).
 *
 * `category` present → persistent sidebar badge (store). Absent → transient toast.
 *
 * ALERTS (`warning` / `error`) are special: they always go to the alert log
 * behind the footer warnings popover; they never pop as a toast.
 * Users were drowning in them; developers still want them in their face.
 *
 * `forceToast` opts a SINGLE alert back into toasting in every mode. Reserve it
 * for the case where the alert is the only feedback that an action the user just
 * took did nothing — a silent no-op reads as a broken button. Don't reach for it
 * to make an alert louder; that is how everyone ends up drowning again.
 *
 * `transient` is for an alert about one click rather than a standing condition:
 * it toasts once in every mode, times out, and never enters the warnings log.
 */

export const DEFAULT_DURATION_MS: Record<NotificationLevel, number | null> = {
  info: 6000,
  success: 4000,
  warning: 8000,
  error: null, // sticky until dismissed/replaced
};

/** A `transient` alert never sticks — not even an error — since it is never logged either. */
const TRANSIENT_DURATION_MS = 8000;

/** Tiny synchronous string hash (djb2) for auto-derived ids. */
function djb2(s: string): string {
  let h = 5381;
  for (let i = 0; i < s.length; i++) h = (((h << 5) + h) ^ s.charCodeAt(i)) | 0;
  return (h >>> 0).toString(36);
}

/** The levels that read as "something is wrong" — the footer warnings list. */
export function isAlertLevel(level: NotificationLevel): boolean {
  return level === 'warning' || level === 'error';
}

/** The toasts `ingest.ts` raises for a refused hub request (not the outage/sign-in states). */
const HUB_BROADCAST_IDS = ['cloud-request-rejected', 'cloud-access-denied', 'cloud-not-found'];

/** True for a backend answer built from a hub failure (`HubError.envelope_data` stamps `hub_failure`). */
function carriesHubFailure(error: unknown): boolean {
  const data = (error as { response?: { data?: { data?: { hub_failure?: unknown } } } } | null)?.response?.data?.data;
  return typeof data?.hub_failure === 'string';
}

function dispatch(input: NotificationInput): string {
  const id = input.id ?? `${input.level}:${djb2(input.title)}`;
  const { error, ...rest } = input;
  // No message given: the thrown error says it — the server's own sentence before `Error.message`.
  if (rest.message === undefined && error !== undefined) {
    rest.message = errorMessage(error, typeof error === 'string' ? error : '') || undefined;
  }
  const now = Date.now();
  // A repeat of an alert still in the log keeps its first time and counts up — the details
  // popup says "since … · N times" instead of only the latest.
  const prev = isAlertLevel(input.level) ? useAlertStore.getState().alerts.find((a) => a.id === id) : undefined;
  const data: NotificationData = {
    ...rest,
    id,
    detail:
      rest.detail ??
      (isAlertLevel(input.level)
        ? (errorDetailFrom(error) ?? detailFromRecentCall(input.title, rest.message))
        : undefined),
    firstAt: prev?.firstAt ?? prev?.timestamp ?? now,
    count: (prev?.count ?? 1) + (prev ? 1 : 0),
    timestamp: now,
  };

  // A caller explaining a failed hub call in its own words replaces the hub's generic broadcast for
  // that same call ("Cloud request rejected"): one failure, one toast. The broadcast stays in the log.
  if (isAlertLevel(input.level) && carriesHubFailure(error)) {
    for (const broadcast of HUB_BROADCAST_IDS) closeShown(broadcast);
  }

  // Persistent badge → sidebar feed; not a toast.
  if (data.category) {
    useBadgeStore.getState().upsert(data);
    return id;
  }

  // A centered notification is a blocking dialog, never a toast (NotificationOutlet draws it).
  if (data.location === 'center') {
    useCenterStore.getState().show(data);
    return id;
  }

  // Alerts are logged for the footer warnings popover and never toasted (unless `forceToast`). The explicit dismiss on suppression matters: an alert
  // commonly REPLACES a sticky `notify.busy` toast under the same id (see
  // AssetManagerPopover), so silently skipping the emit would leave that
  // spinner running forever.
  if (isAlertLevel(data.level) && !data.transient) {
    useAlertStore.getState().push(data);
    if (data.logOnly || !data.forceToast) {
      sonnerToast.dismiss(id);
      return id;
    }
  }

  // Transient toast via sonner.
  const ms = data.busy
    ? Infinity
    : data.durationMs !== undefined
      ? data.durationMs
      : data.transient
        ? TRANSIENT_DURATION_MS
        : DEFAULT_DURATION_MS[data.level];
  drawToast(data, ms ?? Infinity);
  useToastStackStore.getState().add(id);
  return id;
}

/** Draw the toast of `data`; one on screen is drawn again in its place, and its time starts over. */
function drawToast(data: NotificationData, duration: number): void {
  const { id } = data;
  sonnerToast.custom((toastId) => renderToast(data, String(toastId)), {
    id,
    duration,
    // However the toast goes — its ×, a swipe, a timer — a question in it is answered "no answer".
    onDismiss: () => {
      useToastStackStore.getState().remove(id);
      settleAsk(id);
    },
    onAutoClose: () => useToastStackStore.getState().remove(id),
  });
}

/** What is in the toast has another size, and its time is kept elsewhere (`ToastWidget`): sonner measures a toast only
 *  when it is drawn. One that is gone stays gone. */
export function resizeToast(data: NotificationData): void {
  if (useToastStackStore.getState().ids.includes(data.id)) drawToast(data, Infinity);
}

/** Take `id` off whichever surface shows it (toast or centered dialog) and answer any question in
 *  it with "no answer" — but leave the badge feed and the alert log alone. */
export function closeShown(id: string): void {
  settleAsk(id);
  sonnerToast.dismiss(id);
  useCenterStore.getState().remove(id);
}

function dismiss(id: string): void {
  closeShown(id);
  useBadgeStore.getState().remove(id);
  useAlertStore.getState().dismiss(id);
}

type LevelInput = Omit<NotificationInput, 'level'>;
const withLevel = (level: NotificationLevel) => (input: LevelInput) => dispatch({ ...input, level });

export const notify = Object.assign(dispatch, {
  info: withLevel('info'),
  success: withLevel('success'),
  warning: withLevel('warning'),
  error: withLevel('error'),
  busy: (input: LevelInput) => dispatch({ ...input, level: 'info', busy: true }),
  dismiss,
});

export { dismiss };
