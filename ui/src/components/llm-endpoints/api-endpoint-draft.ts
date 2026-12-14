/**
 * The API endpoint half of the endpoint dialog's draft: what a root serves, where its key goes, what
 * a call costs, and which paths pass — and the round trip to the hub's JSON.
 *
 * An API endpoint is edited in the SAME dialog as an LLM endpoint (`LlmEndpointDialog`), on the same
 * `EndpointDraft`; the fields an LLM endpoint does not have live under `draft.api`. The key itself is
 * never here: it goes through the `credential` action, as for an LLM root.
 *
 * **Pure — no React.**
 */
import { msg } from '@lingui/core/macro';
import type { MessageDescriptor } from '@lingui/core';
import type { APIEndpoint, APIEndpointPriceFactor, APIEndpointPriceRule, LLMEndpointKind } from '@sdk';

import { emptyDraft, type EndpointDraft } from './endpoint-catalog';
import {
  API_LIMIT_KEYS,
  badNonNegative,
  filtersToForm,
  formToLimits,
  joinLines,
  limitsToForm,
  splitLines,
} from './filters-limits-forms';

/** What a root can be said to serve; anything else is typed (`Other`). */
export const API_KINDS = [
  { id: 'image.generate', label: msg`Images` },
  { id: 'image.edit', label: msg`Image edits` },
  { id: 'video.generate', label: msg`Video` },
] as const;

/**
 * One price rule as the form holds it. `times` is `field`, `field=default`, optionally followed by a
 * value map in braces (`image_size=1{1K:1,2K:1.5,4K:3.4}`), comma separated.
 */
export interface PriceRuleRow {
  path: string;
  usd: string;
  times: string;
}

export interface ApiDraft {
  /** Root only: the kinds it serves, comma separated (`image.generate`). */
  kinds: string;
  /** Root only, create only: the request header the key is written into. */
  header: string;
  /** Root only: how the key is written there (`{value}`, `Bearer {value}`). */
  format: string;
  /** Root only. */
  prices: PriceRuleRow[];
  /** The root's meter as the hub holds it. Only `requests` and `per_call` are edited here. */
  meterKind: string;
  /** Allowed sub paths (globs), one per line. Empty = everything the sources allow. */
  paths: string;
  /** Allowed methods, one per line. Empty = every method. */
  methods: string;
}

export function emptyApiDraft(): ApiDraft {
  return {
    kinds: API_KINDS[0].id,
    header: 'authorization',
    format: 'Bearer {value}',
    prices: [],
    meterKind: 'requests',
    paths: '',
    methods: '',
  };
}

/** A new API endpoint's draft: the shared fields empty, the API ones at their defaults. */
export function emptyApiEndpointDraft(kind: LLMEndpointKind = 'root'): EndpointDraft {
  return {
    ...emptyDraft(kind),
    base_url: '',
    filters: filtersToForm(null),
    limits: limitsToForm(null, API_LIMIT_KEYS),
    api: emptyApiDraft(),
  };
}

function factorText(factor: APIEndpointPriceFactor): string {
  const head =
    factor.default === undefined || factor.default === 1 ? factor.field : `${factor.field}=${factor.default}`;
  const map = factor.map && Object.keys(factor.map).length ? factor.map : null;
  if (!map) return head;
  return `${head}{${Object.entries(map)
    .map(([key, value]) => `${key}:${value}`)
    .join(',')}}`;
}

/** The form text of a rule's multipliers; `parseTimes` reads it back. */
export function timesText(rule: APIEndpointPriceRule): string {
  return (rule.times ?? []).map(factorText).join(', ');
}

/** Split on commas that are not inside a `{…}` value map. */
function splitFactors(text: string): string[] {
  const parts: string[] = [];
  let depth = 0;
  let current = '';
  for (const ch of text) {
    if (ch === '{') depth += 1;
    if (ch === '}') depth = Math.max(0, depth - 1);
    if (ch === ',' && depth === 0) {
      parts.push(current);
      current = '';
    } else {
      current += ch;
    }
  }
  parts.push(current);
  return parts.map((part) => part.trim()).filter(Boolean);
}

function parseFactor(part: string): APIEndpointPriceFactor {
  const brace = part.indexOf('{');
  const head = (brace === -1 ? part : part.slice(0, brace)).trim();
  const [field, fallback] = head.split('=').map((s) => s.trim());
  const factor: APIEndpointPriceFactor = { field };
  if (fallback !== undefined && fallback !== '') factor.default = Number(fallback);
  if (brace !== -1) {
    const body = part.slice(brace + 1, part.lastIndexOf('}') === -1 ? undefined : part.lastIndexOf('}'));
    const map: Record<string, number> = {};
    for (const entry of body.split(',')) {
      const [key, value] = entry.split(':').map((s) => s.trim());
      if (key) map[key] = Number(value);
    }
    if (Object.keys(map).length) factor.map = map;
  }
  return factor;
}

/** Read the form's multiplier text back into the hub's factors (`timesText` writes it). */
export function parseTimes(text: string): APIEndpointPriceFactor[] {
  return splitFactors(text).map(parseFactor);
}

export function apiEndpointDraftFrom(entity: APIEndpoint, kind?: LLMEndpointKind | null): EndpointDraft {
  return {
    ...emptyApiEndpointDraft(kind ?? entity.kind),
    id: entity.id,
    name: entity.name ?? '',
    enabled: entity.enabled ?? true,
    base_url: entity.target?.base_url ?? '',
    limits: limitsToForm(entity.apiLimits, API_LIMIT_KEYS),
    api: {
      kinds: (entity.kinds ?? []).join(', '),
      header: entity.target?.inject?.header ?? '',
      format: entity.target?.inject?.format ?? '{value}',
      prices: (entity.meter?.rules ?? []).map((rule) => ({
        path: rule.path,
        usd: String(rule.usd),
        times: timesText(rule),
      })),
      meterKind: entity.meter?.kind ?? 'requests',
      paths: joinLines(entity.apiFilters?.paths_allow),
      methods: joinLines(entity.apiFilters?.methods_allow),
    },
  };
}

export function kindsOf(text: string): string[] {
  return [
    ...new Set(
      text
        .split(',')
        .map((kind) => kind.trim().toLowerCase())
        .filter(Boolean),
    ),
  ];
}

/** The rows that name a path, as the hub's rules. A row with no path is not a rule. */
export function priceRules(rows: readonly PriceRuleRow[]): APIEndpointPriceRule[] {
  return rows
    .filter((row) => row.path.trim())
    .map((row) => ({
      path: row.path.trim(),
      usd: Number(row.usd.trim() || '0'),
      times: parseTimes(row.times),
    }));
}

export function validateApiEndpointDraft(draft: EndpointDraft): MessageDescriptor[] {
  const problems: MessageDescriptor[] = [];
  const api = draft.api ?? emptyApiDraft();
  if (draft.kind === 'root') {
    if (!draft.id && !/^https:\/\/\S+$/i.test(draft.base_url.trim()))
      problems.push(msg`Base URL must be an https URL.`);
    if (!draft.id && !api.header.trim()) problems.push(msg`Name the header the key is sent in.`);
    if (!draft.id && api.format.split('{value}').length !== 2)
      problems.push(msg`The key format must name the key placeholder exactly once.`);
    const rules = priceRules(api.prices);
    if (rules.some((rule) => !Number.isFinite(rule.usd) || rule.usd < 0))
      problems.push(msg`A price must be a non-negative number.`);
    if (
      rules.some((rule) =>
        (rule.times ?? []).some(
          (f) =>
            !f.field ||
            (f.default !== undefined && !Number.isFinite(f.default)) ||
            Object.values(f.map ?? {}).some((value) => !Number.isFinite(value)),
        ),
      )
    ) {
      problems.push(msg`A price multiplier is a request field, optionally with =default and a {value:factor} map.`);
    }
  } else if (!draft.id && !draft.source) {
    problems.push(msg`Choose the endpoint this one draws from.`);
  }
  if (badNonNegative(draft.limits as Record<string, string>, API_LIMIT_KEYS as readonly string[]).length) {
    problems.push(msg`Limits must be non-negative numbers.`);
  }
  return problems;
}

function apiFilters(api: ApiDraft) {
  return { paths_allow: splitLines(api.paths), methods_allow: splitLines(api.methods).map((m) => m.toUpperCase()) };
}

/**
 * The entity JSON a save sends. Never the key. The target (base URL and where the key goes) is sent
 * on create only: the hub freezes it, because whoever could repoint it could aim the stored key at
 * another host. A meter the form does not edit (`json_usage`) is left as the hub holds it.
 */
export function buildApiEntityJson(draft: EndpointDraft, editing: boolean): Record<string, unknown> {
  const api = draft.api ?? emptyApiDraft();
  const json: Record<string, unknown> = {
    name: draft.name.trim(),
    enabled: draft.enabled,
    filters: apiFilters(api),
    limits: formToLimits(draft.limits, API_LIMIT_KEYS),
  };
  if (draft.kind !== 'root') return json;
  json.kinds = kindsOf(api.kinds);
  if (api.meterKind !== 'json_usage') {
    const rules = priceRules(api.prices);
    json.meter = rules.length ? { kind: 'per_call', rules } : { kind: 'requests', rules: [] };
  }
  if (!editing) {
    json.target = {
      base_url: draft.base_url.trim(),
      inject: { header: api.header.trim().toLowerCase(), format: api.format },
    };
  }
  return json;
}

/** The `allocate` body: what the new endpoint gets; the endpoint it draws from is the URL. */
export function buildApiAllocateBody(draft: EndpointDraft) {
  return {
    name: draft.name.trim(),
    filters: apiFilters(draft.api ?? emptyApiDraft()),
    limits: formToLimits(draft.limits, API_LIMIT_KEYS),
  };
}
