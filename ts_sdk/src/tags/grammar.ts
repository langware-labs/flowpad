/**
 * Shared dot-taxonomy grammar — THE single owner of tag string rules.
 *
 * One grammar serves every dot-separated vocabulary in the system: bus tags
 * (`flow.step.done`), subscription patterns (`graph_workflow.*`), and the kind ontology
 * (`application.web` — see models/Kind.ts, now a shim over this module).
 * Python twin: `flow_sdk/tags/grammar.py`; parity is pinned by the
 * `grammar` section of `tests/fixtures/flow_event_contract.json`.
 *
 * Two match semantics, deliberately named apart and never merged:
 * - `tagMatches(pattern, tag)` — SUBSCRIPTION glob. `*` matches exactly
 *   one segment; a trailing `*` matches any remaining suffix.
 * - `tagIsWithin(tag, prefix)` — HIERARCHY prefix (exact-or-descendant):
 *   `workload` contains `workload.service.http`. Lenient (trim+lower, never
 *   throws) so capability matchers can call it on untrusted strings.
 *
 * Namespaces: a user-world tag starts with a `--<ns>--` segment
 * (`--acme--.orders.created`). The marker is legal ONLY as the first segment.
 */

// Same segment character class as the legacy KIND_PATTERN — existing kinds
// and bus tags all remain valid by construction.
export const TAG_PATTERN = /^[a-z0-9_-]+(?:\.[a-z0-9_-]+)*$/;

/** A namespace marker segment: `--<ns>--` with a non-empty simple name. */
export const NAMESPACE_SEGMENT_PATTERN = /^--([a-z0-9_]+)--$/;

/** A validated tag name (branded — obtain via {@link asTag}/{@link tryTag}). */
export type TagStr = string & { readonly __tag: unique symbol };

/**
 * Normalize (trim + lower) and validate a tag name. Throws on invalid.
 * The STRICT gate — used wherever a tag is adopted as data. The bus itself
 * never calls this on emit (the bus stays permissive; see EventBus.ts).
 */
export function normalizeTag(value: string): TagStr {
  if (typeof value !== 'string') throw new Error('tag must be a string');
  const normalized = value.trim().toLowerCase();
  if (!TAG_PATTERN.test(normalized)) {
    throw new Error(`Invalid tag: ${value}`);
  }
  const segments = normalized.split('.');
  for (let i = 1; i < segments.length; i++) {
    if (NAMESPACE_SEGMENT_PATTERN.test(segments[i])) {
      throw new Error('a --namespace-- marker is only legal as the first segment');
    }
  }
  return normalized as TagStr;
}

/** Null-returning brand cast for untrusted input. */
export function tryTag(value: unknown): TagStr | null {
  if (typeof value !== 'string') return null;
  try {
    return normalizeTag(value);
  } catch {
    return null;
  }
}

/** True when `value` normalizes into a valid tag name. */
export function isValidTag(value: unknown): value is string {
  return tryTag(value) !== null;
}

/**
 * `value` folded into a valid tag, or `null` when nothing usable is left.
 * The LENIENT door, for a tag a person typed or a file carries
 * (`Meeting Notes` -> `meeting-notes`, `project/alpha` -> `project.alpha`):
 * lower, `/` is a level, a space is a `-`, any other character is dropped.
 * Never throws. Python twin: `to_tag`.
 */
export function toTag(value: unknown): TagStr | null {
  if (typeof value !== 'string') return null;
  const folded = value
    .trim()
    .toLowerCase()
    .replace(/\//g, '.')
    .replace(/[ \t\r\n]+/g, '-')
    .replace(/[^a-z0-9_.-]/g, '')
    .split('.')
    .filter(Boolean)
    .join('.');
  return tryTag(folded);
}

/**
 * Every usable tag in `values`, converted, in order, once each. `values` is a
 * list, or the one-line string a file header may hold (`"a, b"`, `"[a, b]"`).
 */
export function toTags(values: unknown): TagStr[] {
  let items: unknown = values;
  if (typeof items === 'string') {
    items = items.trim().replace(/^\[/, '').replace(/\]$/, '').split(',');
  }
  if (!Array.isArray(items)) return [];
  const out: TagStr[] = [];
  for (const item of items) {
    const tag = toTag(item);
    if (tag && !out.includes(tag)) out.push(tag);
  }
  return out;
}

export function tagSegments(tag: string): string[] {
  return tag.split('.');
}

/**
 * Split `--acme--.orders.created` → `['acme', 'orders.created']`.
 * System tags (no marker) return `[null, tag]` unchanged.
 */
export function splitNamespace(tag: string): [string | null, string] {
  const dot = tag.indexOf('.');
  const head = dot === -1 ? tag : tag.slice(0, dot);
  const m = NAMESPACE_SEGMENT_PATTERN.exec(head);
  if (m) return [m[1], dot === -1 ? '' : tag.slice(dot + 1)];
  return [null, tag];
}

/**
 * Inverse of `splitNamespace`: `("acme", "orders.created")` →
 * `--acme--.orders.created`.
 *
 * A blank namespace returns the tag unchanged — the system namespace is the
 * DEFAULT and is never written as a marker. Throws on a namespace name the
 * marker cannot hold, so a bad name fails here rather than producing a tag
 * `normalizeTag` will reject later.
 */
export function joinNamespace(ns: string | null | undefined, tag: string): string {
  if (!ns) return tag;
  const marker = `--${ns}--`;
  if (!NAMESPACE_SEGMENT_PATTERN.test(marker)) {
    throw new Error(`Invalid namespace: ${ns}`);
  }
  return tag ? `${marker}.${tag}` : marker;
}

/** Dot ancestors from broadest to narrowest (strict — normalizes first). */
export function tagAncestors(tag: string, includeSelf = false): string[] {
  const segments = normalizeTag(tag).split('.');
  const count = includeSelf ? segments.length : segments.length - 1;
  return Array.from({ length: count }, (_, index) => segments.slice(0, index + 1).join('.'));
}

// ── subscription glob (the bus semantics) ──────────────────────────────────

/** Segment-wise glob core over pre-split lists (hot path — no allocation). */
export function segmentsMatch(p: string[], t: string[]): boolean {
  for (let i = 0; i < p.length; i++) {
    if (p[i] === '*' && i === p.length - 1) return t.length >= i + 1;
    if (i >= t.length) return false;
    if (p[i] !== '*' && p[i] !== t[i]) return false;
  }
  return t.length === p.length;
}

/**
 * Segment-wise glob over the dot path. `*` matches exactly one segment; a
 * TRAILING `*` matches any remaining suffix (so `app.*` matches
 * `app.route.loaded`). No partial-segment matching — `app.rou*` is not a thing.
 */
export function tagMatches(pattern: string, tag: string): boolean {
  if (pattern === '*') return true;
  return segmentsMatch(pattern.split('.'), tag.split('.'));
}

/**
 * THE pattern grammar gate (TAG triggers, flow subscriptions): a pointed
 * problem string, or null when valid. Segments must be tag segments or `*`;
 * a bare `*` is rejected (it would fire on every event). Python twin:
 * `tag_pattern_problem`.
 */
export function tagPatternProblem(pattern: string | null | undefined): string | null {
  const stripped = (pattern ?? '').trim();
  if (!stripped) return 'a non-empty tag pattern is required';
  if (stripped === '*') {
    return (
      'pattern "*" would fire on EVERY event in the system — ' +
      'subscribe to a family (e.g. "entity.*", "graph_workflow.*") instead'
    );
  }
  const segments = stripped.split('.');
  for (let i = 0; i < segments.length; i++) {
    const seg = segments[i];
    if (seg === '*') continue;
    if (!TAG_PATTERN.test(seg)) {
      return `segment "${seg}" is not a valid tag segment (lowercase letters, numbers, '_', '-', or '*')`;
    }
    if (NAMESPACE_SEGMENT_PATTERN.test(seg) && i !== 0) {
      return 'a --namespace-- marker is only legal as the first segment';
    }
  }
  return null;
}

export function isValidTagPattern(pattern: string | null | undefined): boolean {
  return tagPatternProblem(pattern) === null;
}

// ── hierarchy prefix (the ontology semantics) ───────────────────────────────

/**
 * Exact-or-descendant containment: `workload` contains
 * `workload.service.http`. LENIENT — trim+lower without grammar validation,
 * never throws (capability resolution calls this on untrusted strings).
 */
export function tagIsWithin(tag: string, prefix: string): boolean {
  const t = tag.trim().toLowerCase();
  const p = prefix.trim().toLowerCase();
  return t === p || t.startsWith(`${p}.`);
}

/**
 * Derive the parent → children adjacency implied by dot-paths. Includes
 * implicit intermediate nodes; roots appear under the `''` key. Pure
 * derivation — the taxonomy graph is never stored.
 */
export function tagTree(names: string[]): Record<string, string[]> {
  const children = new Map<string, Set<string>>();
  for (const name of names) {
    const parts = name.split('.');
    for (let i = 0; i < parts.length; i++) {
      const parent = parts.slice(0, i).join('.');
      const child = parts.slice(0, i + 1).join('.');
      if (!children.has(parent)) children.set(parent, new Set());
      children.get(parent)!.add(child);
    }
  }
  return Object.fromEntries(
    [...children.entries()].map(([parent, kids]) => [parent, [...kids].sort()]),
  );
}

/** The tags under `root` (`''`: all of them) as the lines of a tree, intermediates included; `order` ranks siblings. */
export function tagTreeRows(names: string[], root = '', order: (name: string) => number = () => 0) {
  const tree = tagTree(names.filter((name) => !root || tagIsWithin(name, root)));
  const rows: { name: string; depth: number }[] = [];
  const walk = (parent: string, depth: number) => {
    const under = [...(tree[parent] ?? [])].sort((a, b) => order(a) - order(b)); // equal ones stay A to Z
    for (const name of under) {
      rows.push({ name, depth });
      walk(name, depth + 1);
    }
  };
  walk(root, 0);
  return rows;
}

/** `tag` after `from`, and all under it, became `to`; one outside `from` stays as it is. */
export const movedTag = (tag: string, from: string, to: string) =>
  tagIsWithin(tag, from) ? to + tag.slice(from.length) : tag;

/** A thing's tags with `to` where `from` was; added when `from` is not there (any more). */
export function swapTag(tags: unknown, from: string, to: string): string[] {
  const list: string[] = toTags(tags);
  return [...new Set(list.includes(from) ? list.map((tag) => (tag === from ? to : tag)) : [...list, to])];
}
