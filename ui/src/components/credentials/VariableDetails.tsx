import * as React from 'react';
import { Trans, useLingui } from '@lingui/react/macro';
import { CredentialRequirement, type CredentialManifestVar } from '@sdk';
import { Button } from '@src/components/ui/button';
import { Input } from '@src/components/ui/input';
import { Checkbox } from '@src/components/ui/checkbox';
import { Popover, PopoverContent, PopoverTrigger } from '@src/components/ui/popover';
import { errorMessage } from '@src/lib/error-message';

/** One variable's editor, behind its row's Edit: a new value (empty keeps the one it has) and its details,
 *  saved together by its own Save. */
export function VariableDetails({ name, spec, onSave }: {
  name: string;
  spec: CredentialManifestVar;
  /** `spec` is absent when no detail was touched: the value alone is saved. */
  onSave: (value: string, spec: CredentialManifestVar | undefined) => Promise<void>;
}) {
  const { t } = useLingui();
  const [open, setOpen] = React.useState(false);
  const [value, setValue] = React.useState('');
  const [patch, setPatch] = React.useState<CredentialManifestVar>();
  const [saving, setSaving] = React.useState(false);
  const [error, setError] = React.useState('');
  const shown = { ...spec, ...patch };
  const change = (next: CredentialManifestVar) => setPatch((was) => ({ ...was, ...next }));
  const fields = [
    { key: 'label', label: t`Label` },
    { key: 'hint', label: t`Hint` },
    { key: 'pattern', label: t`Validation pattern` },
    { key: 'help_url', label: t`Help URL` },
  ] as const;
  const save = async (event: React.FormEvent) => {
    event.preventDefault();
    setSaving(true);
    setError('');
    try {
      await onSave(value, patch);
      setValue('');
      setPatch(undefined);
      setOpen(false);
    } catch (cause) {
      setError(errorMessage(cause, t`Could not save. Your edits are still here; try again.`));
    } finally {
      setSaving(false);
    }
  };
  return (
    <Popover open={open} onOpenChange={setOpen}>
      <PopoverTrigger asChild>
        <Button type="button" variant="ghost" size="sm" className="h-7 px-2 text-xs" aria-label={t`Edit ${name}`}>
          <Trans>Edit</Trans>
        </Button>
      </PopoverTrigger>
      <PopoverContent align="end" className="w-80 p-3" aria-label={t`Edit ${name}`}>
        <form className="space-y-3" onSubmit={(event) => void save(event)}>
          <div className="break-all text-sm font-medium">{name}</div>
          <fieldset disabled={saving} className="space-y-2">
            <label className="block space-y-1 text-xs">
              <span><Trans>Value</Trans></span>
              <Input className="h-8 text-xs" type={(shown.secret ?? true) ? 'password' : 'text'} autoComplete="new-password"
                value={value} placeholder={t`Unchanged`} onChange={(event) => setValue(event.target.value)} />
            </label>
            {fields.map(({ key, label }) => (
              <label key={key} className="block space-y-1 text-xs">
                <span>{label}</span>
                <Input className="h-8 text-xs" value={shown[key] ?? ''}
                  onChange={(event) => change({ [key]: event.target.value })} />
              </label>
            ))}
            <label className="block space-y-1 text-xs">
              <span><Trans>Required</Trans></span>
              <select className="h-8 w-full rounded-md border bg-background px-2" value={shown.required ?? ''}
                onChange={(event) => change({ required: event.target.value as CredentialRequirement })}>
                <option value="" disabled><Trans>Default</Trans></option>
                <option value={CredentialRequirement.MUST}><Trans>Required</Trans></option>
                <option value={CredentialRequirement.OPTIONAL}><Trans>Optional</Trans></option>
                <option value={CredentialRequirement.ONE_OF}><Trans>One of a group</Trans></option>
              </select>
            </label>
            <label className="flex items-center gap-2 text-xs">
              <Checkbox checked={shown.secret ?? true} onCheckedChange={(checked) => change({ secret: checked === true })} />
              <Trans>Secret (mask value)</Trans>
            </label>
          </fieldset>
          <p className="text-xs text-muted-foreground"><Trans>One-of requires at least two variables in the same credential.</Trans></p>
          {error && <p role="alert" className="text-xs">{error}</p>}
          <div className="flex justify-end">
            <Button type="submit" size="sm" className="h-7" disabled={saving || (!value && !patch)}>
              {saving ? <Trans>Saving…</Trans> : <Trans>Save</Trans>}
            </Button>
          </div>
        </form>
      </PopoverContent>
    </Popover>
  );
}
