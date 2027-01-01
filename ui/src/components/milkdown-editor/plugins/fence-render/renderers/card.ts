import { t } from '@lingui/core/macro';
/**
 * A `card` block renders as a form of its kind (`flow_sdk/cards`).
 *
 *     ```card
 *     id: tapo
 *     kind: brand          # a data_schema kind
 *     status: route
 *     route: ../providers/smartthings.md
 *     ```
 *
 * The kind's fields and what is wrong with the block come from the backend
 * (`POST /api/v1/cards/form`), which runs the same check as `flow cards check`,
 * so the card and the CLI never disagree. Each field draws by its shape: text,
 * an `enum:` as a dropdown, a bool as a toggle, a number, a list of words as
 * chips, a `.md` path as a link (a plain anchor, so the editor opens it the way
 * it opens the doc's own links). Anything else is shown as it is written.
 *
 * An edit changes one value in the block's YAML (`card-edit.ts`) and goes into
 * the document through `ctx.commit` — the file is the only store.
 */

import apiClient from '@sdk/client';
import { enumValues, unwrap, type KindForm, type Shape } from '@sdk';
import { parse as parseYaml } from 'yaml';

import { registerFenceRenderer, type FenceRenderContext, type FenceRenderer } from '../registry';
import { editable, el } from './dom';
import { applyCardEdit, type CardValue } from './card-edit';

interface CardForm {
  kind: string;
  form: KindForm | null;
  problems: string[];
}

/** The block's kind form and problems. Asked on every render (a render follows an edit): the
 *  schema may have changed since, and a stale "no problems" would be a lie. */
function cardForm(source: string, root: string | null): Promise<CardForm> {
  return apiClient.post<CardForm>('/api/v1/cards/form', { source, root: root ?? '' });
}

const isMdPath = (value: unknown): value is string =>
  typeof value === 'string' && /\.md(#.*)?$/.test(value) && !value.includes('://');

/** Writes one field. The host does not re-render after the card's own write, so the card keeps the
 *  source it wrote (the next edit applies to it, not to the one it was drawn from) and repaints its
 *  problems itself. */
type Write = (name: string, value: CardValue) => void;

function fieldControl(
  name: string,
  shape: Shape | null,
  value: unknown,
  write: Write,
  ctx: FenceRenderContext,
): HTMLElement {
  const set = (next: CardValue) => write(name, next);
  const { optional, base } = shape === null ? { optional: true, base: null } : unwrap(shape);
  const choices = shape === null ? null : enumValues(shape);
  const testId = `card-field-${name}`;

  if (choices) {
    const select = el('select', 'card-block-select');
    select.setAttribute('data-testid', testId);
    select.disabled = !ctx.editable;
    if (optional || value === undefined) select.appendChild(new Option('—', ''));
    // A value outside the list stays visible, as written, until it is changed.
    const list = typeof value === 'string' && value && !choices.includes(value) ? [...choices, value] : choices;
    list.forEach((choice) => select.appendChild(new Option(choice, choice, false, choice === value)));
    select.value = typeof value === 'string' ? value : '';
    select.addEventListener('change', () => set(select.value || undefined));
    return select;
  }
  if (base === 'bool') {
    const box = el('input', 'card-block-toggle');
    box.type = 'checkbox';
    box.checked = value === true;
    box.disabled = !ctx.editable;
    box.setAttribute('data-testid', testId);
    box.addEventListener('change', () => set(box.checked));
    return box;
  }
  // A list arrives as `['string']`, or as the text `[string]` when it was written optional (`?[string]`).
  const isList = Array.isArray(base) || (typeof base === 'string' && base.startsWith('['));
  if (
    isList &&
    (Array.isArray(value) || value === undefined) &&
    (value ?? []).every((v: unknown) => typeof v === 'string')
  ) {
    const words = (value as string[] | undefined) ?? [];
    const wrap = el('div', 'lw-card-chips');
    wrap.setAttribute('data-testid', testId);
    if (!ctx.editable) {
      words.forEach((word) => wrap.appendChild(isMdPath(word) ? link(word) : el('span', 'lw-card-tag-chip', word)));
      return wrap;
    }
    // Editable: the list is one line, comma separated.
    wrap.appendChild(
      editable('card-block-edit-list', words.join(', ') || '+', `${testId}-edit`, ctx.editable, (next) => {
        const items =
          next === '+'
            ? []
            : next
                .split(',')
                .map((s) => s.trim())
                .filter(Boolean);
        set(items.length ? items : undefined);
      }),
    );
    return wrap;
  }
  if (value !== undefined && typeof value === 'object') {
    const raw = el('pre', 'card-block-raw', JSON.stringify(value, null, 2));
    raw.setAttribute('data-testid', testId);
    return raw;
  }
  const text = value === undefined || value === null ? '' : String(value);
  const wrap = el('div', 'card-block-value');
  if (isMdPath(value)) wrap.appendChild(link(value));
  const numeric = base === 'int' || base === 'float';
  wrap.appendChild(
    editable('card-block-edit', text || '—', testId, ctx.editable, (next) => {
      if (next === '—') return;
      set(numeric && !Number.isNaN(Number(next)) ? Number(next) : next);
    }),
  );
  return wrap;
}

function link(target: string): HTMLElement {
  const anchor = el(
    'a',
    'card-block-link',
    target
      .split('/')
      .at(-1)!
      .replace(/\.md(#.*)?$/, ''),
  );
  anchor.setAttribute('href', target);
  anchor.title = target;
  return anchor;
}

/** @internal — exported for tests, which need the card without a NodeView. */
export async function renderCardBlock(code: string, host: HTMLElement, ctx: FenceRenderContext): Promise<void> {
  const body = parseYaml(code) as unknown;
  if (!body || typeof body !== 'object' || Array.isArray(body))
    throw new Error(t`A card is a YAML mapping with an id and a kind.`);
  const values = body as Record<string, unknown>;
  const { kind, form, problems } = await cardForm(code, ctx.host.documentProjectRoot());

  let current = code;
  const write: Write = (name, value) => {
    const next = applyCardEdit(current, name, value);
    if (next.trimEnd() === current.trimEnd()) return;
    if (!ctx.commit(next, current)) return;
    current = next;
    void cardForm(next, ctx.host.documentProjectRoot()).then(
      (answer) => current === next && paintProblems(card, answer.problems),
      () => {},
    );
  };

  const card = el('div', 'card-block');
  card.setAttribute('data-testid', 'card-block');
  const head = el('div', 'card-block-head');
  const kindBadge = el('span', 'lw-card-tag-chip', String(values.kind ?? '?'));
  kindBadge.title = kind;
  kindBadge.setAttribute('data-testid', 'card-kind');
  head.appendChild(kindBadge);
  head.appendChild(el('span', 'card-block-id', String(values.id ?? '')));
  card.appendChild(head);

  const fields = form?.fields ?? {};
  const names = [
    ...Object.keys(fields),
    ...Object.keys(values).filter((n) => n !== 'id' && n !== 'kind' && !(n in fields)),
  ];
  for (const name of names) {
    const def = fields[name];
    const row = el('div', 'card-block-row');
    row.setAttribute('data-field', name);
    const label = el('div', 'lw-card-label', name);
    if (def?.description) label.title = def.description;
    row.appendChild(label);
    row.appendChild(fieldControl(name, def?.shape ?? null, values[name], write, ctx));
    card.appendChild(row);
  }
  paintProblems(card, problems);
  host.replaceChildren(card);
}

/** Mark the rows the problems name, and list the problems under the card (none: no list). */
function paintProblems(card: HTMLElement, problems: string[]): void {
  card.querySelectorAll<HTMLElement>('.card-block-row').forEach((row) => {
    const name = row.dataset.field ?? '';
    if (problems.some((p) => p.startsWith(`${name}:`) || p.startsWith(`${name}.`))) row.dataset.problem = 'true';
    else delete row.dataset.problem;
  });
  card.querySelector('.card-block-problems')?.remove();
  if (!problems.length) return;
  const list = el('div', 'card-block-problems');
  list.setAttribute('data-testid', 'card-problems');
  problems.forEach((p) => list.appendChild(el('div', 'card-block-problem', p)));
  card.appendChild(list);
}

export const cardRenderer: FenceRenderer = {
  language: 'card',
  tabLabel: 'Card',
  layout: 'block',
  render: renderCardBlock,
};

registerFenceRenderer(cardRenderer);
