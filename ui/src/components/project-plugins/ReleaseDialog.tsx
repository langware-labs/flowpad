import { t } from '@lingui/core/macro';
import { Trans } from '@lingui/react/macro';
import { Tag } from 'lucide-react';
import { useEffect, useState } from 'react';
import { AgentPlugin, type PluginPart, type PluginPlaceId, type PluginVersionBump, type PluginView } from '@sdk';

import { Button } from '@src/components/ui/button';
import { Checkbox } from '@src/components/ui/checkbox';
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '@src/components/ui/dialog';
import { ScreenLoading } from '@src/components/ui/screen-loading';
import { Textarea } from '@src/components/ui/textarea';
import { describeApiError } from '@src/lib/error-message';
import { listOf } from '@src/lib/list-of';
import { cn } from '@src/lib/utils';

import { Heads, Refused } from './plugin-ui';
import { partName, PlaceIcon, placeName, refusalWords } from './plugin-words';
import { useRefreshPlugin, useReleasePlan } from './use-plugin';

const BUMPS: PluginVersionBump[] = ['first', 'fix', 'new', 'gone'];

/** What goes out, as which version, with what words, and where to. Everything is filled in from what changed. */
export function ReleaseDialog({
  projectId,
  plugin,
  onClose,
  onStarted,
}: {
  projectId: string;
  plugin: PluginView;
  onClose: () => void;
  onStarted: () => void;
}) {
  const refresh = useRefreshPlugin(projectId, plugin.id);
  const { data: plan } = useReleasePlan(plugin.id);
  const [picked, setPicked] = useState<PluginVersionBump | null>(null);
  const [typed, setTyped] = useState<string | null>(null);
  const [kept, setKept] = useState<string[]>([]);
  const [off, setOff] = useState<ReadonlySet<PluginPlaceId>>(new Set());
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState('');
  // A new suggestion (a part was kept) is taken, whatever was picked before it.
  const suggested = plan?.suggested;
  useEffect(() => setPicked(null), [suggested]);

  const bump = picked ?? suggested ?? 'new';
  const version = plan?.versions[bump] ?? '';
  // Kept for now is not kept for good: the people who use it hear that before it goes.
  const later = kept.length > 0 ? [t`${listOf(kept)} will go away in a later version.`] : [];
  const notes = typed ?? [plan?.notes ?? '', ...later].filter(Boolean).join('\n');
  const bumpWords: Record<PluginVersionBump, string> = {
    first: t`The first release`,
    fix: t`A fix`,
    new: t`Something new`,
    gone: t`Something is gone`,
  };
  const reach: Record<PluginPlaceId, string> = {
    github: t`Live at once`,
    flowpad: t`Live at once`,
    claude: t`Live after its scan`,
    codex: t`Reviewed by people`,
  };
  const act = async (run: () => Promise<unknown>, after?: () => void) => {
    setBusy(true);
    setRefused('');
    try {
      await run();
      await refresh();
      after?.();
    } catch (error) {
      const { code, message } = describeApiError(error);
      setRefused(refusalWords(code, message));
    } finally {
      setBusy(false);
    }
  };
  const release = () =>
    act(
      () =>
        AgentPlugin.release(
          plugin.id,
          version,
          notes,
          (plan?.places ?? []).filter((p) => !off.has(p)),
        ),
      () => {
        onClose();
        onStarted();
      },
    );
  const keepAll = (gone: PluginPart[]) =>
    act(async () => {
      for (const part of gone) await AgentPlugin.keep(plugin.id, part);
      setTyped(null);
      setKept(gone.map(partName));
    });

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="max-w-[560px]" data-testid="plugin-release-dialog">
        <DialogHeader>
          <DialogTitle>
            <Trans>
              Release {plugin.name} {version}
            </Trans>
          </DialogTitle>
        </DialogHeader>
        {!plan ? (
          <ScreenLoading />
        ) : (
          <>
            <div>
              <span className="text-xs font-medium">
                <Trans>Version</Trans>
              </span>
              <div className="mt-1.5 flex gap-2" role="radiogroup" aria-label={t`Version`}>
                {BUMPS.filter((b) => plan.versions[b]).map((b) => (
                  <button
                    key={b}
                    type="button"
                    role="radio"
                    aria-checked={b === bump}
                    onClick={() => setPicked(b)}
                    className={cn(
                      'flex flex-1 flex-col gap-0.5 rounded-md border px-3 py-2 text-start',
                      b === bump
                        ? 'border-primary bg-primary/10'
                        : 'border-border text-muted-foreground hover:bg-muted/60',
                    )}
                    data-testid={`plugin-version-${b}`}
                  >
                    <span className="text-sm font-medium">{plan.versions[b]}</span>
                    <span className="text-xs text-muted-foreground">{bumpWords[b]}</span>
                  </button>
                ))}
              </div>
            </div>
            {plan.gone.length > 0 && <Gone gone={plan.gone} busy={busy} onKeep={() => void keepAll(plan.gone)} />}
            <label className="flex flex-col gap-1.5">
              <span className="text-xs font-medium">
                <Trans>What is new</Trans>
              </span>
              <Textarea
                className="min-h-[92px] leading-6"
                value={notes}
                onChange={(e) => setTyped(e.target.value)}
                data-testid="plugin-release-notes"
              />
            </label>
            <div>
              <span className="text-xs font-medium">
                <Trans>Goes to</Trans>
              </span>
              <ul className="mt-1.5 flex flex-col divide-y rounded-md border">
                {plan.places.map((place) => (
                  <li key={place}>
                    <label
                      className={cn(
                        'flex items-center gap-3 px-3 py-2',
                        place !== 'github' && 'cursor-pointer hover:bg-muted/60',
                      )}
                      title={place === 'github' ? t`The others install from it` : undefined}
                    >
                      <Checkbox
                        checked={!off.has(place)}
                        disabled={place === 'github'}
                        onCheckedChange={(on) => {
                          const next = new Set(off);
                          if (on) next.delete(place);
                          else next.add(place);
                          setOff(next);
                        }}
                        data-testid={`plugin-release-to-${place}`}
                      />
                      <PlaceIcon id={place} />
                      <span className="min-w-0 flex-1 truncate text-sm">
                        {place === 'github' && plan.repo ? t`GitHub, ${plan.repo}` : placeName(place)}
                      </span>
                      <span className="shrink-0 text-xs text-muted-foreground">{reach[place]}</span>
                    </label>
                  </li>
                ))}
              </ul>
            </div>
          </>
        )}
        {refused && <Refused>{refused}</Refused>}
        <DialogFooter>
          <Button size="sm" variant="outline" onClick={onClose}>
            <Trans>Cancel</Trans>
          </Button>
          <Button
            size="sm"
            disabled={!plan || !notes.trim() || busy}
            onClick={() => void release()}
            data-testid="plugin-release-confirm"
          >
            <Tag className="h-3.5 w-3.5" />
            <Trans>Release {version}</Trans>
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/** People lose a part with this version: say so, and offer to keep it for now. */
function Gone({ gone, busy, onKeep }: { gone: PluginPart[]; busy: boolean; onKeep: () => void }) {
  const names = listOf(gone.map(partName));
  const one = gone.length === 1;
  return (
    <Heads
      testId="plugin-gone"
      action={
        <Button size="sm" variant="outline" disabled={busy} onClick={onKeep} data-testid="plugin-keep">
          {one ? <Trans>Keep {names} for now</Trans> : <Trans>Keep them for now</Trans>}
        </Button>
      }
    >
      {one ? (
        <Trans>{names} is gone. People who use it lose it when they update.</Trans>
      ) : (
        <Trans>{names} are gone. People who use them lose them when they update.</Trans>
      )}
    </Heads>
  );
}
