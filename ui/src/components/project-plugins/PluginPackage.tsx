import { t } from '@lingui/core/macro';
import { Trans } from '@lingui/react/macro';
import { KeyRound, Loader2 } from 'lucide-react';
import { useState } from 'react';
import type { PluginPackage } from '@sdk';

import { EditDeclaredCredential } from '@src/components/credentials/EditDeclaredCredential';
import { Button } from '@src/components/ui/button';
import { listOf } from '@src/lib/list-of';

import { countsLine, keyWords } from './plugin-words';

const missing = (plugin: PluginPackage) => plugin.asks.find((ask) => !ask.entered);

/** What a project's row for a plugin says: the version that is out, what is off here, else what is in it. */
export function packageSub(plugin: PluginPackage): string {
  if (plugin.newer) {
    const note = plugin.newer_notes.split('\n')[0];
    return note ? t`${plugin.newer} is out: ${note}` : t`${plugin.newer} is out`;
  }
  if (!plugin.runs_on && !missing(plugin)) return t`${listOf(plugin.runs)}: off on this computer`;
  return `${t`Plugin`} · ${countsLine(plugin.counts)}`;
}

/** What the plugin waits for from the person: a key it asks for, a yes to what starts by itself, a new version. */
export function PluginPackageActions({
  projectId,
  plugin,
  busy,
  disabled,
  onTurnOn,
  onUpdate,
  onKeyEntered,
}: {
  projectId: string;
  plugin: PluginPackage;
  /** This row's own action is running. */
  busy: boolean;
  disabled: boolean;
  onTurnOn: () => void;
  onUpdate: () => void;
  onKeyEntered: () => void;
}) {
  const [entering, setEntering] = useState<string | null>(null);
  const ask = missing(plugin);
  const spinner = busy && <Loader2 className="animate-spin" />;
  return (
    <>
      {ask ? (
        <Button
          size="sm"
          variant="outline"
          disabled={disabled}
          onClick={() => setEntering(ask.credential)}
          data-testid="plugin-package-key"
        >
          <KeyRound />
          <Trans>Enter your {keyWords(ask.name)}</Trans>
        </Button>
      ) : (
        !plugin.runs_on && (
          <Button
            size="sm"
            variant="outline"
            disabled={disabled}
            title={t`${listOf(plugin.runs)} came with the plugin and runs by itself. It stays off until you turn it on.`}
            onClick={onTurnOn}
            data-testid="plugin-package-turn-on"
          >
            {!plugin.newer && spinner}
            <Trans>Turn on</Trans>
          </Button>
        )
      )}
      {plugin.newer && (
        <Button size="sm" disabled={disabled} onClick={onUpdate} data-testid="plugin-package-update">
          {spinner}
          <Trans>Update to {plugin.newer}</Trans>
        </Button>
      )}
      {entering && (
        <EditDeclaredCredential
          typeid={entering}
          projectId={projectId}
          onClose={() => setEntering(null)}
          onSaved={() => {
            setEntering(null);
            onKeyEntered();
          }}
          onRefreshed={onKeyEntered}
        />
      )}
    </>
  );
}
