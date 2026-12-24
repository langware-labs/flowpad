/**
 * One automation at a glance, over the screen it was opened from: what it does, how its runs stand, its switch,
 * Run now, delete — and the way to its page. Mount it only while it is open: the automation is read (and polled) here.
 */
import { Trans, useLingui } from '@lingui/react/macro';
import { ArrowRight, Trash2 } from 'lucide-react';
import { showDeleteAssetModal } from '@src/components/assets/delete-asset-modal';
import { EntityCardRows } from '@src/components/entity-card/EntityCardRows';
import { Button } from '@src/components/ui/button';
import { Switch } from '@src/components/ui/switch';
import {
  useAutomation,
  useDeleteAutomation,
  useRunOnce,
  useSetAutomationEnabled,
} from '@src/hooks/automations/useAutomations';
import { errorMessage } from '@src/lib/error-message';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { notify } from '@src/notifications';
import { canSwitch, RunNow } from './AutomationRow';
import { nextRunOf, useAutomationWords } from './automation-words';

export function AutomationQuickCard({ triggerId, onClose }: { triggerId: string; onClose: () => void }) {
  const { t } = useLingui();
  const words = useAutomationWords();
  const { navigation } = useDockNavigation();
  const { automation: a, isLoading, error } = useAutomation(triggerId);
  const setEnabled = useSetAutomationEnabled();
  const runOnce = useRunOnce();
  const remove = useDeleteAutomation();

  if (!a) {
    return (
      <p className="p-2.5 text-xs text-muted-foreground" data-testid="automation-card-empty">
        {isLoading ? <Trans>Loading…</Trans> : errorMessage(error, t`Could not load this automation`)}
      </p>
    );
  }

  const when = words.when(a.when);
  const prompt = a.then.find((part) => part.prompt)?.prompt;
  const last = a.last_run;
  const ended = words.ended(a.ended_reason);
  const rows = [
    { label: t`Runs`, value: a.max_runs ? t`${a.fires} of ${a.max_runs}` : `${a.fires}` },
    { label: t`Last run`, value: last ? `${words.at(last.ts)} · ${words.status(last.status)}` : '' },
    { label: t`Next run`, value: ended ? '' : words.at(nextRunOf(a)) },
    ended ? { label: ended, value: words.at(a.ended_at) } : { label: t`Ends`, value: words.at(a.until) },
  ].filter((row) => row.value);
  const failed = (title: string) => (e: Error) =>
    notify.error({ title, message: errorMessage(e, title), forceToast: true });

  return (
    <div data-testid="automation-card">
      <div className="space-y-1.5 p-2.5">
        <div className="flex items-center gap-2">
          <p className="min-w-0 flex-1 truncate text-sm font-semibold text-foreground" title={a.name}>
            {a.name}
          </p>
          {ended ? (
            <span
              className="shrink-0 rounded-full border border-border px-1.5 text-[11px] text-muted-foreground"
              data-testid="automation-card-ended"
            >
              {ended}
            </span>
          ) : (
            <Switch
              checked={a.enabled}
              disabled={setEnabled.isPending || !canSwitch(a)}
              onCheckedChange={(enabled) =>
                setEnabled.mutate({ triggerId, enabled }, { onError: failed(t`Could not change it`) })
              }
              aria-label={a.enabled ? t`Turn off` : t`Turn on`}
              data-testid="automation-card-toggle"
            />
          )}
          {!a.read_only && (
            <Button
              variant="ghost"
              size="icon"
              className="size-6 shrink-0 text-muted-foreground hover:text-foreground"
              onClick={() => {
                onClose();
                showDeleteAssetModal({
                  name: a.name,
                  description: words.deleteNote(a),
                  onConfirm: () => remove.mutateAsync(triggerId),
                });
              }}
              title={t`Delete`}
              aria-label={t`Delete`}
              data-testid="automation-card-delete"
            >
              <Trash2 className="size-3.5" aria-hidden />
            </Button>
          )}
        </div>
        <p className="text-[11px] text-muted-foreground" data-testid="automation-card-when">
          {ended || a.enabled ? when : `${when} · ${t`Off`}`}
        </p>
        {prompt && prompt !== a.name && (
          <p className="line-clamp-2 text-xs text-foreground/90" title={prompt}>
            {prompt}
          </p>
        )}
        <EntityCardRows rows={rows} />
      </div>
      <div className="flex items-center justify-between border-t px-1 py-1">
        <RunNow
          busy={runOnce.isPending}
          onClick={() =>
            runOnce.mutate({ triggerId, source: a.source }, { onError: failed(t`Could not run ${a.name}`) })
          }
          testId="automation-card-run"
          title={t`Run it once now, even if it is off. It shows up in Runs as a test.`}
        />
        <Button
          variant="ghost"
          size="sm"
          className="gap-1"
          onClick={() => {
            onClose();
            navigation.openDock(DockPointer.forAutomations({ trigger: triggerId }));
          }}
          data-testid="automation-card-open"
        >
          <Trans>Open automation</Trans>
          <ArrowRight className="size-3.5 rtl:rotate-180" aria-hidden />
        </Button>
      </div>
    </div>
  );
}
