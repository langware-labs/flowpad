import { useEffect, useMemo, useState, type ChangeEvent } from 'react';
import { useLingui } from '@lingui/react/macro';
import { ChevronDown } from 'lucide-react';

import { Button } from '@src/components/ui/button';
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from '@src/components/ui/dropdown-menu';
import { Input } from '@src/components/ui/input';
import { Textarea } from '@src/components/ui/textarea';
import { cn } from '@src/lib/utils';

/** A row's text field: saved on blur, and only when it changed; emptied, the field is dropped. */
export function AgentTextInput({
  label,
  value,
  placeholder,
  className,
  multiline = false,
  onCommit,
  testId,
}: {
  label: string;
  value?: string | null;
  /** A text of several lines, kept as typed. */
  multiline?: boolean;
  placeholder?: string;
  className?: string;
  onCommit: (value: string | undefined) => void;
  testId?: string;
}) {
  const current = value ?? '';
  const [draft, setDraft] = useState(current);
  useEffect(() => setDraft(current), [current]);
  const props = {
    value: draft,
    placeholder,
    'aria-label': label,
    onChange: (e: ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => setDraft(e.target.value),
    onBlur: () => {
      const next = draft.trim();
      if (next !== current) onCommit(next === '' ? undefined : next);
    },
    'data-testid': testId,
  };
  return multiline ? (
    <Textarea {...props} rows={2} className={cn('min-h-8 text-xs', className)} />
  ) : (
    <Input {...props} className={cn('h-8 text-xs', className)} />
  );
}

/** The comma-separated names typed in a list field. */
export function namesOf(text: string | undefined): string[] {
  return (text ?? '')
    .split(',')
    .map((name) => name.trim())
    .filter(Boolean);
}

/** A row's picker of several named things: a menu of checkboxes that says what is picked. */
export function AgentPickList({
  label,
  shown,
  options,
  picked,
  all,
  onPick,
  className,
  testId,
}: {
  label: string;
  /** What the closed picker says. */
  shown: string;
  options: { name: string; description?: string }[];
  picked: string[];
  /** "Everything": picked when `on`, and then no single one can be. */
  all?: { label: string; on: boolean; onChange: (on: boolean) => void };
  onPick: (names: string[]) => void;
  className?: string;
  testId: string;
}) {
  const keepOpen = (e: Event) => e.preventDefault();
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button
          variant="outline"
          size="sm"
          aria-label={label}
          className={cn('justify-between bg-transparent font-normal', className)}
          data-testid={testId}
        >
          <span className="truncate">{shown}</span>
          <ChevronDown className="h-4 w-4 opacity-50" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end" className="max-h-72">
        {all && (
          <>
            <DropdownMenuCheckboxItem checked={all.on} onCheckedChange={all.onChange} onSelect={keepOpen}>
              {all.label}
            </DropdownMenuCheckboxItem>
            <DropdownMenuSeparator />
          </>
        )}
        {options.map(({ name, description }) => (
          <DropdownMenuCheckboxItem
            key={name}
            checked={!!all?.on || picked.includes(name)}
            disabled={all?.on}
            onSelect={keepOpen}
            onCheckedChange={(on) => onPick(on ? [...picked, name] : picked.filter((p) => p !== name))}
            title={description}
          >
            {name}
          </DropdownMenuCheckboxItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

interface PhoneNumber {
  country_code: string;
  number: string;
}

/**
 * The agent's phone number as its two stored parts. Saves once both parts are filled (or both are
 * cleared, which drops the field); the backend normalises `+972` / `050-000-0000` and refuses what is
 * not a number.
 */
export function AgentPhoneFields({
  value,
  onSave,
  onCancel,
}: {
  value?: PhoneNumber | null;
  onSave: (value: PhoneNumber | undefined) => void;
  onCancel: () => void;
}) {
  const { t } = useLingui();
  const [draft, setDraft] = useState({ country_code: value?.country_code ?? '', number: value?.number ?? '' });
  const next = useMemo(() => ({ country_code: draft.country_code.trim(), number: draft.number.trim() }), [draft]);
  return (
    <div className="flex flex-wrap items-center gap-2" data-testid="agent-phone-field">
      <Input
        className="h-8 w-20 text-xs"
        value={draft.country_code}
        placeholder="+972"
        inputMode="tel"
        aria-label={t`Country code`}
        onChange={(e) => setDraft((d) => ({ ...d, country_code: e.target.value }))}
      />
      <Input
        className="h-8 w-40 text-xs"
        value={draft.number}
        placeholder="050-000-0000"
        inputMode="tel"
        aria-label={t`Phone number`}
        onChange={(e) => setDraft((d) => ({ ...d, number: e.target.value }))}
      />
      <Button
        size="sm"
        disabled={!next.country_code !== !next.number}
        onClick={() => onSave(next.number ? next : undefined)}
        data-testid="agent-phone-save"
      >
        {t`Save`}
      </Button>
      <Button size="sm" variant="ghost" onClick={onCancel}>
        {t`Cancel`}
      </Button>
    </div>
  );
}
