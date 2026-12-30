/**
 * The message automations' forms, kept while the person goes from one automation to another: each is its own page
 * (`AutomationsView` keys them), and going back to one finds what was typed. Leaving the automation pages drops them.
 */
import type { ReportTo, RuleStep } from '@sdk';
import { deepEqual } from '@sdk/utils/deep-equal';
import { createContext, useCallback, useContext, useState, type Dispatch, type ReactNode, type SetStateAction } from 'react';
import type { AutomationsRoute } from './automations-pointer';

export interface RuleDraft {
  /** null = named after what it catches and does. */
  name: string | null;
  message_tags: string[];
  enabled: boolean;
  catch: string;
  /** Data source ids. Empty = any channel. */
  sources: string[];
  /** The Then, in order. Empty on a rule whose `then` this screen does not edit. */
  steps: RuleStep[];
  /** The run's answer goes into the message's conversation, for this person only (else: Automations). */
  report_to: ReportTo;
}

export interface RuleForm {
  base: RuleDraft;
  draft: RuleDraft;
  /** The version of the chat's last proposal that is in this draft. */
  took: number;
}

type Forms = Record<string, RuleForm | null>;
const Held = createContext<[Forms, Dispatch<SetStateAction<Forms>>] | null>(null);

export function MessageRuleDrafts({ children }: { children: ReactNode }) {
  return <Held.Provider value={useState<Forms>({})}>{children}</Held.Provider>;
}

/** The new automation of an address. The address of one browsed to from it is the same but for `trigger`. */
export const newFormKey = (route: AutomationsRoute): string =>
  `new:${route.recipe ?? ''}:${route.source ?? ''}:${route.tag ?? ''}:${route.message ?? ''}`;

export const isEdited = (form: RuleForm | null | undefined): boolean => !!form && !deepEqual(form.draft, form.base);

/** Every form held, by automation id or `newFormKey`; the one under `key`, and what changes it. */
export function useRuleForms(key: string) {
  const held = useContext(Held);
  if (!held) throw new Error('useRuleForms needs MessageRuleDrafts');
  const [forms, setForms] = held;
  const setForm = useCallback(
    (next: (form: RuleForm | null) => RuleForm | null) =>
      setForms((all) => {
        const was = all[key] ?? null;
        const now = next(was);
        return now === was ? all : { ...all, [key]: now };
      }),
    [key, setForms],
  );
  /** Saved as it is, as this automation. A new one goes on as that one, so the next new one starts empty. */
  const savedAs = useCallback(
    (id: string) =>
      setForms(({ [key]: form, ...rest }) => (form ? { ...rest, [id]: { ...form, base: form.draft } } : rest)),
    [key, setForms],
  );
  return { forms, form: forms[key] ?? null, setForm, savedAs };
}
