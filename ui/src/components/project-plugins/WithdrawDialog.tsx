import { Trans } from '@lingui/react/macro';
import { useState } from 'react';
import { AgentPlugin, type PluginRelease } from '@sdk';

import { Button } from '@src/components/ui/button';
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from '@src/components/ui/dialog';
import { Textarea } from '@src/components/ui/textarea';
import { describeApiError } from '@src/lib/error-message';

import { Refused } from './plugin-ui';
import { refusalWords } from './plugin-words';
import { usePluginReleases } from './use-plugin';

/** The version a plugin gets when `version` is withdrawn: one fix up. */
const oneUp = (version: string) => version.replace(/(\d+)$/, (n) => String(Number(n) + 1));

/** Take the newest version back: people get the one before it again, as the next version. */
export function WithdrawDialog({
  pluginId,
  release,
  onClose,
  onStarted,
}: {
  pluginId: string;
  release: PluginRelease;
  onClose: () => void;
  onStarted: () => void;
}) {
  const { data: releases = [] } = usePluginReleases(pluginId);
  const [why, setWhy] = useState('');
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState('');
  const { version } = release;
  const before =
    releases.slice(releases.findIndex((r) => r.version === version) + 1).find((r) => !r.withdrawn)?.version ?? '';
  const next = oneUp(version);
  const withdraw = async () => {
    setBusy(true);
    setRefused('');
    try {
      await AgentPlugin.withdraw(pluginId, version, why.trim());
      onStarted();
      onClose();
    } catch (error) {
      const { code, message } = describeApiError(error);
      setRefused(refusalWords(code, message));
      setBusy(false);
    }
  };
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-[480px]" data-testid="plugin-withdraw-dialog">
        <DialogHeader>
          <DialogTitle>
            <Trans>Withdraw {version}?</Trans>
          </DialogTitle>
          <DialogDescription>
            <Trans>
              People get {before} again, as {next}. Everyone who already has {version} gets it as their next update.
            </Trans>
          </DialogDescription>
        </DialogHeader>
        <label className="flex flex-col gap-1.5">
          <span className="text-xs font-medium">
            <Trans>Why</Trans>
          </span>
          <Textarea autoFocus value={why} onChange={(e) => setWhy(e.target.value)} data-testid="plugin-withdraw-why" />
          <span className="text-xs text-muted-foreground">
            <Trans>People see this beside {version}.</Trans>
          </span>
        </label>
        {refused && <Refused>{refused}</Refused>}
        <DialogFooter>
          <Button size="sm" variant="outline" onClick={onClose}>
            <Trans>Cancel</Trans>
          </Button>
          <Button
            size="sm"
            variant="destructive"
            disabled={!why.trim() || busy}
            onClick={() => void withdraw()}
            data-testid="plugin-withdraw-confirm"
          >
            <Trans>Withdraw {version}</Trans>
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
