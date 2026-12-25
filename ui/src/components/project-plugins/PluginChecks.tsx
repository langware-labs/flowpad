import { t } from '@lingui/core/macro';
import { Trans } from '@lingui/react/macro';
import { ChevronDown, CircleCheck, CircleX, TriangleAlert, Undo2, Wrench } from 'lucide-react';
import { type ReactNode, useState } from 'react';
import { AgentPlugin, type PluginView } from '@sdk';

import { ItemChip } from '@src/components/items/ItemCard';
import { Button } from '@src/components/ui/button';
import { ScreenLoading } from '@src/components/ui/screen-loading';
import { describeApiError } from '@src/lib/error-message';
import { cn } from '@src/lib/utils';

import { Refused, Section } from './plugin-ui';
import { checkWords, fixWords, passedWords, placeName, refusalWords } from './plugin-words';
import { PluginTests } from './PluginTests';
import { usePluginChecks, useRefreshPlugin } from './use-plugin';

const MARKS = {
  bad: { Icon: CircleX, tone: 'text-red-500' },
  warn: { Icon: TriangleAlert, tone: 'text-amber-500' },
  ok: { Icon: CircleCheck, tone: 'text-emerald-600' },
};

function CheckRow({
  mark,
  title,
  sub,
  chip,
  control,
  testId,
}: {
  mark: keyof typeof MARKS;
  title: ReactNode;
  sub: ReactNode;
  chip?: ReactNode;
  control?: ReactNode;
  testId: string;
}) {
  const { Icon, tone } = MARKS[mark];
  return (
    <li
      className={cn('flex items-start gap-3 px-3 py-2.5', mark === 'bad' && 'border-l-2 border-red-500 bg-red-500/15')}
      data-testid={testId}
    >
      <Icon className={cn('mt-0.5 h-4 w-4 shrink-0', tone)} />
      <span className="min-w-0 flex-1">
        <span className="flex flex-wrap items-center gap-2 text-sm font-medium">
          {title}
          {chip && <ItemChip>{chip}</ItemChip>}
        </span>
        <span className="block break-words text-xs text-muted-foreground">{sub}</span>
      </span>
      {control}
    </li>
  );
}

/** What stops a release, what one place refuses, what is worth knowing; what Flowpad put right, with Undo. */
export function PluginChecks({ projectId, plugin }: { projectId: string; plugin: PluginView }) {
  const refresh = useRefreshPlugin(projectId, plugin.id);
  const { data } = usePluginChecks(plugin.id);
  const [busy, setBusy] = useState(false);
  const [refused, setRefused] = useState('');
  const [showPassed, setShowPassed] = useState(false);
  if (!data) return <ScreenLoading />;

  const act = async (run: () => Promise<unknown>) => {
    setBusy(true);
    setRefused('');
    try {
      await run();
    } catch (error) {
      const { code, message } = describeApiError(error);
      setRefused(refusalWords(code, message));
    } finally {
      await refresh();
      setBusy(false);
    }
  };

  const toFix = data.checks.filter((c) => c.level === 'blocks' || c.level === 'place_refuses');
  const notes = data.checks.filter((c) => c.level === 'note');
  // A check with a fixed row above it is told there, not counted again among the passed.
  const fixedCodes = new Set(data.fixed.map((f) => f.code));
  const passed = data.checks.filter((c) => c.level === 'passed' && !fixedCodes.has(c.code));
  const fixable = toFix.filter((c) => c.fixable).length;

  return (
    <div className="flex flex-col gap-6">
      <Section
        title={toFix.length ? <Trans>{toFix.length} to fix</Trans> : <Trans>Nothing to fix</Trans>}
        action={
          fixable > 0 && (
            <Button
              size="sm"
              disabled={busy}
              onClick={() => void act(() => AgentPlugin.fix(plugin.id))}
              data-testid="plugin-fix"
            >
              <Wrench className="h-3.5 w-3.5" />
              {fixable < toFix.length ? (
                <Trans>Fix {fixable} for me</Trans>
              ) : fixable === 1 ? (
                <Trans>Fix it</Trans>
              ) : fixable === 2 ? (
                <Trans>Fix both</Trans>
              ) : (
                <Trans>Fix all</Trans>
              )}
            </Button>
          )
        }
      >
        <div className="flex flex-col gap-2">
          {refused && <Refused>{refused}</Refused>}
          <ul className="flex flex-col divide-y overflow-hidden rounded-md border">
            {toFix.map((check, i) => {
              const words = checkWords(check);
              const blocks = check.level === 'blocks';
              const place = check.place ? placeName(check.place) : '';
              return (
                <CheckRow
                  key={`${check.code}-${i}`}
                  mark={blocks ? 'bad' : 'warn'}
                  {...words}
                  chip={blocks ? t`Blocks the release` : t`${place} refuses it`}
                  testId={`plugin-check-${check.code}`}
                />
              );
            })}
            {data.fixed.map((fix) => (
              <CheckRow
                key={`${fix.code}-${fix.path}`}
                mark="ok"
                {...fixWords(fix)}
                control={
                  <Button
                    size="sm"
                    variant="ghost"
                    disabled={busy}
                    onClick={() => void act(() => AgentPlugin.undoFix(plugin.id, fix))}
                    data-testid={`plugin-undo-${fix.code}`}
                  >
                    <Undo2 className="h-3.5 w-3.5" />
                    <Trans>Undo</Trans>
                  </Button>
                }
                testId={`plugin-fixed-${fix.code}`}
              />
            ))}
            {notes.map((check, i) => (
              <CheckRow
                key={`${check.code}-${i}`}
                mark="warn"
                {...checkWords(check)}
                testId={`plugin-check-${check.code}`}
              />
            ))}
            {passed.length > 0 && (
              <li>
                <button
                  type="button"
                  className="flex w-full items-center gap-3 px-3 py-2.5 text-start text-sm text-muted-foreground hover:bg-muted/60"
                  aria-expanded={showPassed}
                  onClick={() => setShowPassed(!showPassed)}
                  data-testid="plugin-checks-passed"
                >
                  <CircleCheck className="h-4 w-4 shrink-0 text-emerald-600" />
                  <span className="flex-1">
                    {passed.length === 1 ? (
                      <Trans>1 more check passed</Trans>
                    ) : (
                      <Trans>{passed.length} more checks passed</Trans>
                    )}
                  </span>
                  <ChevronDown className={cn('h-4 w-4 transition-transform', showPassed && 'rotate-180')} />
                </button>
                {showPassed && (
                  <ul className="flex flex-col gap-1 pb-3 pe-3 ps-10 text-xs text-muted-foreground">
                    {passed.map((c) => (
                      <li key={c.code}>{passedWords(c.code)}</li>
                    ))}
                  </ul>
                )}
              </li>
            )}
          </ul>
        </div>
      </Section>
      <PluginTests projectId={projectId} pluginId={plugin.id} />
    </div>
  );
}
