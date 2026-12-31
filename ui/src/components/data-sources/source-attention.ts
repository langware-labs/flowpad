/**
 * Why a source is not delivering — THE classifier, read by the channel mark and by what is
 * wrong everywhere (`errors-of.ts`), so the two never disagree.
 *
 * `attentionReason` names the kind from the SDK's own getters and carries the source's
 * own words when it has any (its setup note, its last error); `null` means it listens.
 * `ATTENTION` holds everything else a surface needs to know about a kind, in one row:
 * how the mark draws it and the sentence to fall back on. What fixes it is its error's card.
 */
import { i18n, type MessageDescriptor } from '@lingui/core';
import { msg } from '@lingui/core/macro';
import type { DataSource, SetupNeed } from '@sdk';

/** unresolved / setup / parked / paused are never polled until a person acts — the four reasons
 *  `DataSource.poll_refusal` gives; held keeps polling but a file waits on a person; retrying is the scheduler's own backoff after a transient failure, shown so an empty channel
 *  explains itself. */
export type AttentionKind = 'unresolved' | 'setup' | 'parked' | 'paused' | 'held' | 'retrying';

export interface AttentionReason {
  kind: AttentionKind;
  /** The source's own words, or empty when it has none. */
  text: string;
  /** A source in setup that waits on a sign-in: which one. It names the strip ("Needs GitHub sign-in"). */
  need?: SetupNeed;
}

export function attentionReason(source: DataSource): AttentionReason | null {
  if (source.isUnresolved) return { kind: 'unresolved', text: '' };
  if (source.needsSetup) {
    const need = (source.setup_needs ?? []).find((n) => n.kind === 'connection');
    return { kind: 'setup', text: source.setup_detail || '', ...(need ? { need } : {}) };
  }
  if (source.isParked) {
    const code = (source.error_code || '').replace(/_/g, ' ');
    return { kind: 'parked', text: [code, source.error_detail || ''].filter(Boolean).join(': ') };
  }
  if (source.isPaused) return { kind: 'paused', text: '' };
  if (source.isHeld) return { kind: 'held', text: source.error_detail || '' };
  if (source.isRetrying) return { kind: 'retrying', text: source.error_detail || '' };
  return null;
}

/** How a channel draws one source: lit, dashed, or parked — a person must act, so it is counted in
 *  the channel line's warnings chip instead of being drawn as a mark. */
export type ChannelMark = 'on' | 'off' | 'parked';

interface AttentionFacts {
  /** Retrying still draws lit — the scheduler will finish on its own. */
  mark: ChannelMark;
  /** What a person reads first, when the kind has ONE name for every source in it — the source's own
   *  words are then the detail behind it, never the headline. */
  headline?: MessageDescriptor;
  /** What is wrong, when the source has no words of its own. */
  fallback: MessageDescriptor;
}

export const ATTENTION: Record<AttentionKind, AttentionFacts> = {
  unresolved: {
    mark: 'parked',
    fallback: msg`Not evaluated yet — nothing has decided how this source starts, so it is not polled.`,
  },
  setup: {
    mark: 'parked',
    headline: msg`Setup required`,
    fallback: msg`Finish setup, then press Verify.`,
  },
  parked: {
    mark: 'parked',
    fallback: msg`The last poll failed on a configuration error.`,
  },
  paused: {
    mark: 'off',
    fallback: msg`Paused — nothing is fetched from this channel.`,
  },
  held: {
    mark: 'parked',
    fallback: msg`A file changed both here and remotely, so write-back wrote neither.`,
  },
  retrying: {
    mark: 'on',
    fallback: msg`The last poll failed; the scheduler retries on its own.`,
  },
};

/** A failure in the source's own words, without the engine's "Data source error: <driver> —" label. */
export const ownWords = (detail: string | null | undefined): string =>
  (detail || '').replace(/^Data source error:\s*(?:\S+\s+—\s+)?/, '');

/** What a source waiting on a sign-in is called: its provider's name, else the provider id. */
const needTitle = (need: SetupNeed): string => need.title || need.name || '';

/** A source's mark, from the one classifier: lit unless its kind says otherwise. */
export const markOf = (reason: AttentionReason | null): ChannelMark => (reason ? ATTENTION[reason.kind].mark : 'on');

/** Whether a person must act on this source before it delivers again. */
export const needsPerson = (source: DataSource): boolean => markOf(attentionReason(source)) === 'parked';
/** A source that is listening: on, with nothing for a person to do. */
export const isListening = (source: DataSource): boolean => markOf(attentionReason(source)) === 'on';

/** The first words a surface shows: the sign-in it waits on, the kind's one name when it has one, else what
 *  is wrong. */
export const attentionHeadline = (reason: AttentionReason): string => {
  if (reason.need) {
    const title = needTitle(reason.need);
    return reason.need.state === 'needs_reauth'
      ? i18n._(msg`${title} sign-in needs renewing`)
      : i18n._(msg`Needs ${title} sign-in`);
  }
  const { headline } = ATTENTION[reason.kind];
  return headline ? i18n._(headline) : attentionText(reason);
};

/** What is wrong, in the source's words or the kind's fallback sentence. */
export const attentionText = (reason: AttentionReason): string =>
  reason.text || i18n._(ATTENTION[reason.kind].fallback);
