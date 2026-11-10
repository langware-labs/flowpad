import { LLMFundingKind, LLMSourceAuthority, type LLMSource } from '@sdk';
import { msg } from '@lingui/core/macro';
import type { MessageDescriptor } from '@lingui/core';
import { AlertCircle, Cloud, CircleUserRound, KeyRound, type LucideIcon } from 'lucide-react';

/**
 * How a funding verdict LOOKS.
 *
 * Extracted when the Connections table grew harness rows, and a second,
 * hand-written ladder had already drifted from this one — most damagingly on
 * `proven`, the strongest verdict the backend can issue, which the copy read as
 * "nobody has asked". Those rows now draw a backend-composed `ConnectionSpec`
 * and the WORD they show is decided in Python, so only the dot is left here and
 * only this screen still draws one. The drift pin moved with the fold: it is
 * `test_a_probed_harness_reads_connected` in `tests/unit/test_connection_status.py`.
 */

/** Authority → dot. Keyed by the enum, so a new authority is a type error.
 *
 *  Proven and cached stay distinguishable on purpose: a probed device login is
 *  evidence; an endpoint we merely believe is reachable is not the same claim,
 *  and flattening them would let a caller treat an assumption as a fact. */
const AUTHORITY_DOT: Record<LLMSourceAuthority, string> = {
  [LLMSourceAuthority.Proven]: 'bg-emerald-400',
  [LLMSourceAuthority.Cached]: 'bg-emerald-400/50',
  [LLMSourceAuthority.Presumed]: 'bg-amber-400/70',
};

const UNKNOWN_DOT = 'bg-muted-foreground/40';

/**
 * The dot for one row.
 *
 * Ineligibility wins over authority, and that ordering is the whole point.
 * `_key_sources` reports `PROVEN` for a provider with NO key — correctly, since it
 * listed the store and an absence is as authoritative as a presence — so reading
 * authority alone put a confident green dot beside "no openrouter key is stored on
 * this machine" next to a disabled button. Authority says how much the answer is
 * worth; the dot has to say what the answer WAS.
 */
export function dotFor(source: LLMSource | undefined): string {
  if (!source || !source.eligible) return UNKNOWN_DOT;
  return AUTHORITY_DOT[source.authority] ?? UNKNOWN_DOT;
}

/**
 * What KIND of thing pays, as a glyph and a sentence.
 *
 * Keyed on `LLMFundingKind` — the kind of the ENDPOINT a verdict names — and never on
 * `Capability.auth_mode`. That distinction is the whole reason this table is here: `auth_mode`
 * is the preference the user *stated*, and the resolver may legitimately not have honoured it.
 * Read the kind off `LLMFundingStatus.endpoints[resolved.endpoint_typeid]` and a surface
 * cannot lie.
 *
 * `short` is the ONE word a row carries for its state — "Plan", "API key", "LLM Endpoint" — and
 * it doubles as the answer to "what pays": a harness has exactly one of these, never "signed in"
 * AND "plan". The Assistants & keys modal, the footer chip and the sources page all read this
 * table, so the vocabulary cannot drift between them.
 *
 * A total `Record` over the enum, like `AUTHORITY_DOT` above, so a fourth funding kind is a
 * type error here rather than a silently missing glyph.
 */
export interface FundingGlyph {
  Icon: LucideIcon;
  className: string;
  /** The sentence, for a tooltip. */
  label: MessageDescriptor;
  /** The word, for a pill. */
  short: MessageDescriptor;
}

const KIND_GLYPH: Record<LLMFundingKind, FundingGlyph> = {
  [LLMFundingKind.Device]: {
    Icon: CircleUserRound,
    className: '',
    label: msg`Funded by your vendor subscription`,
    short: msg`Plan`,
  },
  [LLMFundingKind.ApiKey]: {
    Icon: KeyRound,
    className: '',
    label: msg`Funded by a stored API key`,
    short: msg`API key`,
  },
  [LLMFundingKind.Hub]: {
    Icon: Cloud,
    className: '',
    label: msg`Funded by a hub endpoint`,
    short: msg`LLM Endpoint`,
  },
};

/** What nothing-funds-this looks like. Amber, because it is the state that stops a spawn. */
export const NO_FUNDING_GLYPH: FundingGlyph = {
  Icon: AlertCircle,
  className: 'text-amber-500',
  label: msg`No LLM source funds this harness`,
  short: msg`No source`,
};

/** A harness whose own login is the missing piece: nothing pays, and signing in would fix it. */
export const SIGNED_OUT_GLYPH: FundingGlyph = {
  Icon: CircleUserRound,
  className: 'text-amber-500',
  label: msg`Not signed in to this assistant`,
  short: msg`Signed out`,
};

/** The glyph for a funding kind, falling back to the refusal glyph for an unknown one. */
export function glyphForFundingKind(kind: string | undefined): FundingGlyph {
  return KIND_GLYPH[kind as LLMFundingKind] ?? NO_FUNDING_GLYPH;
}
