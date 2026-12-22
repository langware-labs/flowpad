import { t } from '@lingui/core/macro';
/**
 * A statement's exceptions on its card: the cases its owner allows (`docs/lw.md`).
 *
 * An icon beside the statement's state says how many there are; it opens the list
 * under the sentence, where each one is edited and deleted, and a new one is added.
 * Without exceptions the icon shows on hover only and opens an empty form.
 *
 * What is open, and what is half-typed in a form, is kept in `Panel`s outside the
 * DOM: the card is drawn anew after every edit, a theme change or a change on disk,
 * and none of them may close a list or lose text.
 */

import { Asterisk, Pencil, Plus, Trash2 } from 'lucide-react';

import type { FenceRenderContext } from '../registry';
import { formatSiteLabel } from './breadcrumb-schema';
import { el, iconMarkup, keepAs, ownDirection } from './dom';
import type { LwEdit } from './lw-edit';
import { isAbout, splitAbout, type LwBlock, type LwException, type LwStatement } from './lw-schema';
import { siteChip } from './site-chip';
import { resolveRelPath } from './source-location';
import { cleanText } from './yaml-text';

const EXCEPTION_ICON = iconMarkup(Asterisk, 14);
const EDIT_ICON = iconMarkup(Pencil);
const DELETE_ICON = iconMarkup(Trash2);
const ADD_ICON = iconMarkup(Plus);

/** An exception being written. `at` is its place in the list, or null for a new one. */
interface Draft {
  /** Names its form's fields across redraws, wherever the exception moves to. */
  key: number;
  at: number | null;
  /** The exception as it was when the form opened, and how many there were: how it is found again. */
  was: LwException | null;
  count: number;
  text: string;
  why: string;
  /** One file per line. */
  about: string;
  /** It was changed elsewhere while the form was open. */
  changed?: boolean;
}

/** The exceptions of one statement, open or holding a draft. A statement has no id: its place and its sentence find it. */
export interface Panel {
  index: number;
  text: string;
  open: boolean;
  drafts: Draft[];
}

let drafts = 0;

const same = (a: LwException | undefined, b: LwException | null) => !!a && !!b && JSON.stringify(a) === JSON.stringify(b);

/** Carry the panels over an edit made on this card, before it is drawn again. */
export function followEdit(panels: Panel[], change: LwEdit, block: LwBlock): void {
  const shift = (from: number, by: number) => panels.forEach((p) => p.index >= from && (p.index += by));
  const drop = (index: number) => panels.splice(0, panels.length, ...panels.filter((p) => p.index !== index));
  if (change.kind === 'add') shift(change.at ?? block.statements.length, 1);
  else if (change.kind === 'delete') {
    drop(change.statement);
    shift(change.statement + 1, -1);
  } else if (change.kind === 'move') {
    const moved = panels.find((p) => p.index === change.from);
    const rest = panels.filter((p) => p !== moved);
    rest.forEach((p) => {
      if (p.index > change.from) p.index -= 1;
      if (p.index >= change.to) p.index += 1;
    });
    if (moved) moved.index = change.to;
  } else {
    const panel = panels.find((p) => p.index === change.statement);
    if (!panel) return;
    if (change.kind === 'text') panel.text = cleanText(change.text);
    else if (change.kind === 'exception') panel.drafts = panel.drafts.filter((d) => d.at !== change.at);
    else if (change.kind === 'exception-delete') panel.drafts.forEach((d) => d.at != null && d.at > change.at && (d.at -= 1));
  }
}

/** Find each panel's statement in `block`, which may have been changed by someone else. A draft is never dropped with it. */
export function syncPanels(panels: Panel[], block: LwBlock): void {
  const { statements } = block;
  const taken = new Set<number>();
  const kept = panels.filter((panel) => {
    let at = statements[panel.index]?.text === panel.text ? panel.index : statements.findIndex((s, i) => s.text === panel.text && !taken.has(i));
    if (at < 0 && panel.drafts.length) {
      at = Math.min(panel.index, statements.length - 1);
      panel.drafts.forEach((draft) => (draft.changed = true));
    }
    if (at < 0 || taken.has(at)) return false;
    // Nothing left to show: its last exception was deleted, or undone.
    if (!statements[at].exceptions.length && !panel.drafts.length) return false;
    taken.add(at);
    panel.index = at;
    panel.text = statements[at].text;
    panel.drafts.forEach((draft) => syncDraft(draft, statements[at].exceptions));
    return true;
  });
  panels.splice(0, panels.length, ...kept);
}

function syncDraft(draft: Draft, list: LwException[]): void {
  const { was } = draft;
  if (draft.at != null && was && !same(list[draft.at], was)) {
    let at = list.findIndex((e) => same(e, was));
    if (at < 0) {
      draft.changed = true;
      at = list.findIndex((e) => e.text === was.text);
      // Rewritten in place; or gone, and then saving adds it back.
      if (at < 0 && list.length === draft.count) at = draft.at;
    }
    draft.at = at < 0 ? null : at;
    draft.was = at < 0 ? null : list[at];
  }
  draft.count = list.length;
}

export interface ExceptionsOptions {
  ctx: FenceRenderContext;
  root: string | null;
  panels: Panel[];
  /** Whether exceptions can be added, changed and deleted here. */
  editable: boolean;
  edit: (change: LwEdit) => void;
}

/**
 * Add the exceptions of `statement` to its row: the icon at the end of the row's
 * head, the list under it. In a read-only card the icon of a statement without
 * exceptions only keeps its place, so the states stay aligned.
 */
export function addExceptions(row: HTMLElement, statement: LwStatement, index: number, options: ExceptionsOptions): void {
  const { ctx, root, panels, editable, edit } = options;
  const list = statement.exceptions;
  const count = list.length;

  const toggle = el('button', 'lw-card-exc');
  toggle.type = 'button';
  toggle.setAttribute('data-testid', `lw-exceptions-${index}`);
  toggle.innerHTML = EXCEPTION_ICON;
  if (count) {
    toggle.dataset.count = String(count);
    toggle.append(String(count));
  }
  const says = count === 0 ? t`Add an exception` : count === 1 ? t`1 exception` : t`${count} exceptions`;
  toggle.title = says;
  toggle.setAttribute('aria-label', t`${says}, statement ${index + 1}`);
  row.firstElementChild!.appendChild(toggle);
  if (!count && !editable) {
    toggle.style.visibility = 'hidden';
    return;
  }

  let panel = panels.find((p) => p.index === index);
  let shown: HTMLElement | null = null;

  const newDraft = (at: number | null): Draft => {
    const was = at == null ? null : list[at];
    return { key: ++drafts, at, was, count, text: was?.text ?? '', why: was?.why ?? '', about: was?.about.join('\n') ?? '' };
  };
  /** Open the form for `at` with the caret in it. */
  const write = (at: number | null) => {
    if (!panel!.drafts.some((d) => d.at === at)) panel!.drafts.push(newDraft(at));
    paint();
    shown?.querySelector<HTMLTextAreaElement>(`[data-testid="lw-exception-text-${index}-${at ?? 'new'}"]`)?.focus();
  };
  const cancel = (draft: Draft) => {
    panel!.drafts = panel!.drafts.filter((d) => d !== draft);
    if (!count && !panel!.drafts.length) close();
    else paint();
    toggle.focus();
  };
  const close = () => {
    panel!.open = false;
    toggle.setAttribute('aria-expanded', 'false');
    const leaving = shown;
    if (!leaving) return;
    leaving.classList.remove('is-opening');
    leaving.classList.add('is-closing');
    leaving.inert = true;
    const gone = () => leaving.remove();
    // No motion (reduced motion, or a pane that is not on screen): nothing would ever end.
    const motions = leaving.getAnimations?.() ?? [];
    if (motions.length) void Promise.allSettled(motions.map((m) => m.finished)).then(gone);
    else gone();
    shown = null;
  };

  const paint = (opening = false) => {
    const body = el('div', 'lw-exc-list');
    const formAt = (at: number | null) => panel!.drafts.filter((d) => d.at === at).map((d) => form(d));
    list.forEach((exception, at) => {
      const forms = editable ? formAt(at) : [];
      if (forms.length) body.append(...forms);
      else body.appendChild(item(exception, at));
    });
    if (editable) {
      body.append(...formAt(null));
      if (!panel!.drafts.length) {
        const add = el('button', 'lw-card-add');
        add.type = 'button';
        add.setAttribute('data-testid', `lw-exception-add-${index}`);
        add.innerHTML = ADD_ICON;
        add.appendChild(el('span', '', t`Add exception`));
        add.addEventListener('click', () => write(null));
        body.appendChild(add);
      }
    }
    const next = el('div', `lw-exc-panel${opening ? ' is-opening' : ''}`);
    next.setAttribute('data-testid', `lw-exceptions-list-${index}`);
    const clip = el('div', '');
    clip.appendChild(body);
    next.appendChild(clip);
    if (shown) shown.replaceWith(next);
    else {
      row.querySelectorAll(':scope > .lw-exc-panel').forEach((closing) => closing.remove());
      row.firstElementChild!.after(next);
    }
    shown = next;
    toggle.setAttribute('aria-expanded', 'true');
  };

  const button = (testId: string, label: string, icon: string, onClick: () => void) => {
    const node = el('button', 'lw-exc-btn');
    node.type = 'button';
    node.setAttribute('data-testid', testId);
    node.setAttribute('aria-label', label);
    node.title = label;
    node.innerHTML = icon;
    node.addEventListener('click', onClick);
    return node;
  };

  const item = (exception: LwException, at: number): HTMLElement => {
    const node = el('div', 'lw-exc-item');
    node.setAttribute('data-testid', 'lw-exception');
    const body = el('div', 'lw-exc-body');
    body.appendChild(ownDirection(el('div', '', exception.text)));
    if (exception.why) body.appendChild(ownDirection(el('div', 'lw-exc-why', exception.why)));
    if (exception.about.length) {
      const chips = el('div', 'lw-card-chips');
      exception.about.forEach((where) => {
        const file = splitAbout(where);
        const name = file.relPath.split('/').at(-1)!;
        const chip = siteChip('lw-exception-file', formatSiteLabel({ ...file, relPath: name }), resolveRelPath(file.relPath, root, file.line), ctx);
        chip.title = where;
        chips.appendChild(chip);
      });
      body.appendChild(chips);
    }
    node.appendChild(body);
    if (editable) {
      node.append(
        button(`lw-exception-edit-${index}-${at}`, t`Edit exception`, EDIT_ICON, () => write(at)),
        button(`lw-exception-delete-${index}-${at}`, t`Delete exception`, DELETE_ICON, () =>
          edit({ kind: 'exception-delete', statement: index, at }),
        ),
      );
    }
    return node;
  };

  const form = (draft: Draft): HTMLElement => {
    const node = el('div', 'lw-exc-form');
    const id = `${index}-${draft.at ?? 'new'}`;
    const save = el('button', 'lw-exc-save', t`Save`);
    save.type = 'button';
    save.setAttribute('data-testid', `lw-exception-save-${id}`);
    const problem = el('div', 'lw-exc-note');
    problem.setAttribute('role', 'alert');
    problem.hidden = true;

    const ready = () => (save.disabled = !cleanText(draft.text).trim());
    const field = (name: 'text' | 'why' | 'about', label: string, hint?: string) => {
      const input = keepAs(el('textarea', 'lw-exc-field'), `draft-${draft.key}-${name}`);
      input.rows = 1;
      if (name !== 'about') ownDirection(input);
      input.value = draft[name];
      input.placeholder = label;
      input.setAttribute('aria-label', label);
      input.setAttribute('data-testid', `lw-exception-${name}-${id}`);
      input.spellcheck = false;
      if (hint) input.title = hint;
      input.addEventListener('input', () => {
        draft[name] = input.value;
        problem.hidden = true;
        input.removeAttribute('aria-invalid');
        ready();
      });
      node.appendChild(input);
      return input;
    };
    field('text', t`What is allowed, and when`);
    field('why', t`Why (optional)`);
    const files = field('about', t`Files (optional)`, t`One file per line, from the project's folder`);

    const submit = () => {
      if (ready()) return;
      const about = cleanText(draft.about).split('\n').map((line) => line.trim()).filter(Boolean);
      const bad = about.find((where) => !isAbout(where));
      if (bad) {
        problem.textContent = t`${bad} is not a file inside the project`;
        problem.hidden = false;
        files.setAttribute('aria-invalid', 'true');
        files.focus();
        return;
      }
      const value: LwException = { text: cleanText(draft.text).trim(), why: cleanText(draft.why).trim() || undefined, about };
      edit({ kind: 'exception', statement: index, at: draft.at, value });
    };
    save.addEventListener('click', submit);
    node.addEventListener('keydown', (event) => {
      if (event.isComposing) return;
      if (event.key === 'Enter' && (event.metaKey || event.ctrlKey)) {
        event.preventDefault();
        submit();
      } else if (event.key === 'Escape') {
        event.preventDefault();
        cancel(draft);
      }
    });

    node.appendChild(problem);
    if (draft.changed) node.appendChild(el('div', 'lw-exc-note', t`This changed elsewhere while you were typing. Save keeps your version.`));
    const buttons = el('div', 'lw-exc-actions');
    const dismiss = el('button', '', t`Cancel`);
    dismiss.type = 'button';
    dismiss.setAttribute('data-testid', `lw-exception-cancel-${id}`);
    dismiss.addEventListener('click', () => cancel(draft));
    buttons.append(save, dismiss);
    node.appendChild(buttons);
    ready();
    return node;
  };

  toggle.setAttribute('aria-expanded', 'false');
  toggle.addEventListener('click', () => {
    if (panel?.open) {
      close();
      return;
    }
    if (!panel) panels.push((panel = { index, text: statement.text, open: true, drafts: [] }));
    panel.open = true;
    if (!count && !panel.drafts.length) panel.drafts.push(newDraft(null));
    paint(true);
    if (!count) shown?.querySelector('textarea')?.focus();
  });
  if (panel?.open) paint();
}
