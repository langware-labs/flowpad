import React, { useCallback, useEffect, useState } from 'react';
import { Check, ChevronsUpDown, Loader2, Plus, X } from 'lucide-react';
import { Trans, useLingui } from '@lingui/react/macro';
import { DataSource, FieldType, type DataSourceChoice, type SpecConfigField } from '@sdk';
import { ConnectButton } from '@src/components/oauth/ConnectButton';
import { errorMessage } from '@src/lib/error-message';
import { cn } from '@src/lib/utils';
import { Badge } from '@src/components/ui/badge';
import { Button } from '@src/components/ui/button';
import { Command, CommandEmpty, CommandInput, CommandItem, CommandList } from '@src/components/ui/command';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { failedFetch, fallsBackToTyping, mergeChoices, nextFetch, typedChoice, type ChoiceFetch } from './choice-fetch';
import { splitLines } from './source-form';

/**
 * A config field whose values the provider can list.
 *
 * Three of the twelve providers ask for an id nobody can produce from memory — a shared
 * drive is `0AB1cdEfGhIjKlMnOpQ`. This is the fix for that, and nothing more: ONE flat
 * list, never a tree.
 *
 * **It never becomes a dead end.** Listing needs a live credential and a scope, and a
 * project id GCS cannot infer, so "cannot list" is an ordinary outcome rather than a rare
 * one. When it happens the field falls back to the plain input the form has always had,
 * with the reason beside it — and the caller renders that, so the picker and the input can
 * never both be on screen. When one more sign-in gets the list, the field offers it there.
 *
 * **A value that is not listed can still be entered**: typed whole into the search, when the field's `pattern`
 * says what a whole one is.
 *
 * **The fetch fires on open, not on mount** (unless a saved value has only its id to show). Most edits never
 * touch this field, and each open is a live call out to Google or Slack.
 */
export function ChoiceField({
  fieldKey,
  field,
  provider,
  config,
  offer,
  owner,
  source,
  picked,
  onPicked,
  fallback,
  value = '',
  clearable = false,
  pattern,
}: {
  /** What one whole value looks like (`fieldRules`): lets one that is not listed be typed in. */
  pattern?: string;
  /** A single choice that may stay empty: choosing the picked one again empties it. */
  clearable?: boolean;
  /** The field's value when nothing is picked yet (its default): shown by the name its choice has. */
  value?: string;
  fieldKey: string;
  field: SpecConfigField;
  provider: string;
  /** The draft config so far — GCS cannot list buckets without its `project`. */
  config: Record<string, unknown>;
  /** The driver's choice the source is being made from (`DriverOffer.key`): the list is read with its sign-in. */
  offer?: string;
  /** Whose the source will be: an agent's list is read with what its project holds. */
  owner?: string;
  /** The source being edited: the list is read with its own sign-in. */
  source?: string;
  picked: DataSourceChoice[];
  onPicked: (choices: DataSourceChoice[]) => void;
  /** The ordinary input this field would have had. Rendered INSTEAD of the picker when
   *  the provider cannot list — passed in rather than decided by the caller so the two
   *  can never both appear. */
  fallback: React.ReactNode;
}) {
  const { t } = useLingui();
  const [fetch, setFetch] = useState<ChoiceFetch>({ status: 'unfetched' });
  /** Why the sign-in the refused list needs did not go through. */
  const [signInProblem, setSignInProblem] = useState('');
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState('');
  /** The last list the provider gave, kept while it is asked again: it names the picks that carry only an id. */
  const [listed, setListed] = useState<DataSourceChoice[]>([]);
  const many = field.type === FieldType.LINES;

  const load = useCallback(async () => {
    setFetch({ status: 'loading' });
    try {
      const next = nextFetch(await DataSource.choices(provider, fieldKey, config, offer, owner, source));
      if (next.status === 'ready') setListed(next.choices);
      setFetch(next);
    } catch (error) {
      setFetch(failedFetch(error));
    }
  }, [provider, fieldKey, config, offer, owner, source]);

  const onOpenChange = (next: boolean) => {
    setOpen(next);
    setSearch('');
    // Re-listed on every open, deliberately: a channel created a minute ago should be
    // there, and the answer depends on a draft `project` the user may just have typed.
    if (next) void load();
  };

  const toggle = (choice: DataSourceChoice) => {
    setSearch('');
    if (!many) {
      onPicked(clearable && shown.some((c) => c.id === choice.id) ? [] : [choice]);
      setOpen(false);
      return;
    }
    const already = picked.some((c) => c.id === choice.id);
    onPicked(already ? picked.filter((c) => c.id !== choice.id) : [...picked, choice]);
  };

  // A default with nothing picked yet is shown by its choice's name ("Default · Chrome debug"), not its id, and so
  // is each entry of a saved list, which keeps ids alone: the cases the list is asked for before the field is opened.
  const unnamed = !picked.length && !!value;
  const nameless = unnamed || (many && picked.some((c) => c.name === c.id));
  useEffect(() => {
    if (nameless && fetch.status === 'unfetched') void load();
  }, [nameless, fetch.status, load]);
  const offered = mergeChoices(picked, fetch.status === 'ready' ? listed : []);
  const shown =
    unnamed && fetch.status === 'ready'
      ? listed.filter((c) => c.id === value)
      : picked.map((c) => listed.find((l) => l.id === c.id) ?? c);
  const typed = fetch.status === 'ready' ? typedChoice(search, pattern, offered) : null;
  const typedId = typed?.id;
  const label = shown.length === 1 ? shown[0].name : '';

  // Asked, and the answer was no. Hand the field back to typing for the rest of this
  // dialog — re-offering a picker that just refused would only invite the same click.
  if (fallsBackToTyping(fetch)) {
    const { signIn } = fetch;
    if (signIn) {
      const title = signIn.title || signIn.name || '';
      return (
        <div className="space-y-1">
          {fallback}
          <div className="flex flex-wrap items-center gap-2" data-testid={`ds-choice-sign-in-${fieldKey}`}>
            <p className="text-xs text-amber-600 dark:text-amber-500">
              <Trans>Your {title} sign-in does not let Flowpad show this list.</Trans>
            </p>
            <ConnectButton
              provider={signIn.name ?? ''}
              group={signIn.group}
              scopes={signIn.scopes}
              size="sm"
              variant="outline"
              label={<Trans>Sign in to {title} again</Trans>}
              onGranted={() => {
                setSignInProblem('');
                // What was typed meanwhile is kept: the picker shows picks, not text.
                if (!picked.length && value.trim())
                  onPicked((many ? splitLines(value) : [value.trim()]).map((id) => ({ id, name: id })));
                void load();
              }}
              onError={(e) => setSignInProblem(errorMessage(e, t`The sign-in did not finish.`))}
              listen
              testId={`ds-choice-connect-${fieldKey}`}
            />
          </div>
          {signInProblem && (
            <p className="text-xs text-destructive" role="alert">
              {signInProblem}
            </p>
          )}
        </div>
      );
    }
    return (
      <div className="space-y-1">
        {fallback}
        <p className="text-xs text-amber-600 dark:text-amber-500" data-testid={`ds-choice-detail-${fieldKey}`}>
          {fetch.detail}
        </p>
      </div>
    );
  }

  return (
    <div className="space-y-1">
      {/* `modal`: a click outside closes this list alone, not the dialog the form is in. */}
      <Popover modal open={open} onOpenChange={onOpenChange}>
        <PopoverTrigger asChild>
          <Button
            variant="outline"
            role="combobox"
            aria-expanded={open}
            className="w-full justify-between font-normal"
            data-testid={`ds-choice-${fieldKey}`}
          >
            <span className={cn('truncate', !shown.length && 'text-muted-foreground')}>
              {shown.length === 0 ? (
                field.placeholder || <Trans>Choose…</Trans>
              ) : many && picked.length > 1 ? (
                <Trans>{picked.length} selected</Trans>
              ) : (
                label
              )}
            </span>
            {fetch.status === 'loading' ? (
              <Loader2 className="ms-2 h-4 w-4 shrink-0 animate-spin opacity-50" />
            ) : (
              <ChevronsUpDown className="ms-2 h-4 w-4 shrink-0 opacity-50" />
            )}
          </Button>
        </PopoverTrigger>

        <PopoverContent className="w-[--radix-popover-trigger-width] p-0" align="start">
          <Command>
            <CommandInput placeholder={field.label || fieldKey} value={search} onValueChange={setSearch} />
            <CommandList>
              <CommandEmpty>
                {fetch.status === 'loading' ? <Trans>Loading…</Trans> : <Trans>Nothing found.</Trans>}
              </CommandEmpty>
              {typed && (
                <CommandItem value={typedId} onSelect={() => toggle(typed)} data-testid={`ds-choice-${fieldKey}-typed`}>
                  <Plus className="me-2 h-4 w-4" />
                  <Trans>Add {typedId}</Trans>
                </CommandItem>
              )}
              {offered.map((choice) => (
                <CommandItem
                  key={choice.id}
                  value={`${choice.name} ${choice.id}`}
                  onSelect={() => toggle(choice)}
                  data-testid={`ds-choice-${fieldKey}-${choice.id}`}
                >
                  <Check
                    className={cn('me-2 h-4 w-4', shown.some((c) => c.id === choice.id) ? 'opacity-100' : 'opacity-0')}
                  />
                  <span className="truncate">{choice.name}</span>
                  {choice.detail && <span className="ms-auto ps-2 text-xs text-muted-foreground">{choice.detail}</span>}
                </CommandItem>
              ))}
            </CommandList>
          </Command>
        </PopoverContent>
      </Popover>

      {/* The picks, so a multi-select shows WHAT is chosen without opening the list. */}
      {many && picked.length > 0 && (
        <div className="flex flex-wrap gap-1 pt-1">
          {shown.map((choice) => (
            <Badge key={choice.id} variant="secondary" className="gap-1 font-normal">
              {choice.name}
              <button
                type="button"
                aria-label={`Remove ${choice.name}`}
                onClick={() => onPicked(picked.filter((c) => c.id !== choice.id))}
                className="opacity-60 hover:opacity-100"
              >
                <X className="h-3 w-3" />
              </button>
            </Badge>
          ))}
        </div>
      )}
    </div>
  );
}
