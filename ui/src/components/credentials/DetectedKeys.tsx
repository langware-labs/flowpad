import * as React from 'react';
import type { CredentialManifestVar } from '@sdk';
import { VariableDetails } from './VariableDetails';
import { Trans, useLingui } from '@lingui/react/macro';
import { Button } from '@src/components/ui/button';
import { Input } from '@src/components/ui/input';
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from '@src/components/ui/select';
import { errorMessage } from '@src/lib/error-message';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import type { DetectedGroup } from '@src/components/credentials-view/credential-rows';

export interface DetectedKeyDetails {
  key: string;
  value: string;
  spec?: CredentialManifestVar;
}

const ALL_FILES = 'all';

/**
 * Every variable of every env file, in ONE table: its name (and line), whose file it is in, and its value
 * as dots behind an Edit. The File select narrows the table to one file. The backend finds or creates the
 * credential for each variable saved.
 */
export function DetectedKeys({ groups, file, onFile, owner, onSave }: {
  groups: DetectedGroup[];
  /** The path of the one file shown; null shows them all. From the URL, never local state. */
  file: string | null;
  onFile: (path: string | null) => void;
  /** Whose file a group is: the project's name, or Me. */
  owner: (group: DetectedGroup) => string;
  onSave: (group: DetectedGroup, details: DetectedKeyDetails) => Promise<void>;
}) {
  const { t } = useLingui();
  const { navigation } = useDockNavigation();
  const [adding, setAdding] = React.useState<{ key: string; value: string } | null>(null);
  const [saving, setSaving] = React.useState(false);
  const [error, setError] = React.useState('');
  const shown = groups.filter((group) => !file || group.path === file);
  // A new variable goes to the file shown; with all of them shown, to the first (the project's own).
  const target = shown[0] ?? groups[0];

  const add = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!adding || !target) return;
    setSaving(true);
    setError('');
    try {
      await onSave(target, adding);
      setAdding(null);
    } catch (cause) {
      setError(errorMessage(cause, t`Could not save the variable. Your edits are still here; try again.`));
    } finally {
      setSaving(false);
    }
  };

  return (
    <form onSubmit={(event) => void add(event)} className="rounded-md border" data-testid="environment-variables">
      <header className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 border-b px-3 py-2">
        <h3 className="text-sm font-medium"><Trans>Environment variables</Trans></h3>
        <label className="flex items-center gap-2">
          <span className="text-xs text-muted-foreground"><Trans>File</Trans></span>
          <Select value={file ?? ALL_FILES} onValueChange={(next) => onFile(next === ALL_FILES ? null : next)}>
            <SelectTrigger className="h-8 w-64 text-xs" data-testid="environment-file-select"><SelectValue /></SelectTrigger>
            <SelectContent>
              <SelectItem value={ALL_FILES} className="text-xs"><Trans>All files</Trans></SelectItem>
              {groups.filter((group) => group.path && group.keys.length).map((group) => (
                <SelectItem key={group.path} value={group.path!} className="text-xs">{owner(group)}</SelectItem>
              ))}
            </SelectContent>
          </Select>
        </label>
      </header>
      <div className="hidden grid-cols-3 gap-3 border-b px-3 py-1 text-xs text-muted-foreground sm:grid" aria-hidden="true">
        <span><Trans>Name</Trans></span>
        <span><Trans>File</Trans></span>
        <span><Trans>Value</Trans></span>
      </div>
      <div className="divide-y">
        {shown.flatMap((group) => group.keys.map(({ key, line, spec }) => (
          <div key={`${group.path}:${key}`} className="grid grid-cols-3 items-center gap-x-3 gap-y-1 px-3 py-1" data-testid={`environment-variable-${key}`}>
            <div className="flex min-w-0 items-center justify-between gap-2 text-xs">
              <span className="break-all font-mono">{key}</span>
              {group.path && (
                <button type="button" className="shrink-0 text-muted-foreground underline underline-offset-2 hover:text-foreground"
                  aria-label={t`Open ${key} in ${group.name} at line ${line}`}
                  title={`${group.path}:${line}`}
                  onClick={() => navigation.openFile(group.path!, { line })}>
                  <Trans>line {line}</Trans>
                </button>
              )}
            </div>
            <span className="truncate text-xs text-muted-foreground" title={group.path ?? undefined}>{owner(group)}</span>
            <div className="flex min-w-0 items-center gap-1">
              <span className="flex-1 font-mono text-xs text-muted-foreground" aria-hidden="true">••••••••</span>
              <VariableDetails name={key} spec={spec ?? {}} onSave={(value, patch) => onSave(group, { key, value, spec: patch })} />
            </div>
          </div>
        )))}
        {!shown.some((group) => group.keys.length) && !adding && (
          <p className="px-3 py-3 text-xs text-muted-foreground"><Trans>No environment variables yet.</Trans></p>
        )}
        {adding && (
          <fieldset disabled={saving} className="grid grid-cols-3 items-center gap-3 px-3 py-1">
            <Input className="h-7 font-mono text-xs" value={adding.key} required pattern="[A-Za-z_][A-Za-z0-9_]*" autoFocus
              placeholder={t`NAME`} aria-label={t`New variable name`}
              onChange={(event) => setAdding({ ...adding, key: event.target.value })} />
            <span className="truncate text-xs text-muted-foreground">{target ? owner(target) : ''}</span>
            <div className="flex min-w-0 items-center gap-1">
              <Input className="h-7 text-xs" type="password" autoComplete="new-password" value={adding.value} required
                placeholder={t`Value`} aria-label={t`New variable value`}
                onChange={(event) => setAdding({ ...adding, value: event.target.value })} />
              <Button type="submit" size="sm" className="h-7">{saving ? <Trans>Saving…</Trans> : <Trans>Save</Trans>}</Button>
              <Button type="button" variant="ghost" size="sm" className="h-7 px-2" aria-label={t`Cancel`} onClick={() => setAdding(null)}>×</Button>
            </div>
          </fieldset>
        )}
      </div>
      <footer className="flex flex-wrap items-center justify-between gap-2 border-t px-3 py-2">
        <Button type="button" variant="ghost" size="sm" className="h-7" disabled={!!adding || !target}
          onClick={() => setAdding({ key: '', value: '' })}>
          <Trans>Add variable</Trans>
        </Button>
        {error && <p role="alert" className="w-full text-xs">{error}</p>}
      </footer>
    </form>
  );
}
