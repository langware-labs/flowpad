import { plural, t } from '@lingui/core/macro';
import { Trans } from '@lingui/react/macro';
import { Loader2, Play } from 'lucide-react';
import { useState } from 'react';
import { AgentPlugin, type PluginTest } from '@sdk';

import { Button } from '@src/components/ui/button';
import { describeApiError } from '@src/lib/error-message';

import { Refused, Section } from './plugin-ui';
import { refusalWords, targetName, TargetIcon, testsWords, when } from './plugin-words';
import { usePluginTests, useRefreshPlugin } from './use-plugin';

const GRID = 'grid grid-cols-[180px_150px_150px_minmax(0,1fr)] items-center px-3';

/** What went wrong first; the others are in the hover. */
function missedLine(test: PluginTest): string[] {
  if (test.error) return [test.error];
  return test.missed.map(({ prompt, skill, picked, why }) =>
    picked ? t`“${prompt}” got an answer that misses something: ${why}` : t`“${prompt}” did not pick ${skill}`,
  );
}

function TestRow({ test }: { test: PluginTest }) {
  const missed = missedLine(test);
  const { cases, passed, without } = test;
  return (
    <div className={`${GRID} min-h-[36px] border-t text-sm`} data-testid={`plugin-test-${test.target}`}>
      <span className="flex items-center gap-2 font-medium">
        <TargetIcon target={test.target} />
        {targetName(test.target)}
      </span>
      {!test.ran_at || test.error ? (
        <span className="col-span-2 text-muted-foreground">
          {test.error ? <Trans>Could not run</Trans> : <Trans>Not run yet</Trans>}
        </span>
      ) : (
        <>
          <span>
            <Trans>
              {passed} of {cases}
            </Trans>
          </span>
          <span className="text-muted-foreground">
            <Trans>
              {without} of {cases}
            </Trans>
          </span>
        </>
      )}
      <span className="truncate text-xs text-muted-foreground" title={missed.join('\n') || undefined}>
        {missed[0]}
      </span>
    </div>
  );
}

/** The plugin's test cases in each agent, with it and without it. They run on the person's plan, so when they ask. */
export function PluginTests({ projectId, pluginId }: { projectId: string; pluginId: string }) {
  const { data } = usePluginTests(pluginId);
  const refresh = useRefreshPlugin(projectId, pluginId);
  const [starting, setStarting] = useState(false);
  const [refused, setRefused] = useState('');
  if (!data) return null;

  const run = async () => {
    setStarting(true);
    setRefused('');
    try {
      await AgentPlugin.runTests(pluginId);
    } catch (error) {
      const { code, message } = describeApiError(error);
      setRefused(refusalWords(code, message));
    } finally {
      await refresh();
      setStarting(false);
    }
  };

  const last = data.results
    .flatMap((r) => r.ran_at ?? [])
    .sort()
    .at(-1);
  const count = plural(data.cases, { one: '# case', other: '# cases' });
  const busy = starting || data.running;
  const problem = refused || (data.running ? '' : testsWords(data.error));
  return (
    <Section
      title={<Trans>Tests</Trans>}
      action={
        <span className="flex items-center gap-3">
          <span className="text-xs text-muted-foreground" data-testid="plugin-tests-about">
            {!data.cases ? <Trans>No cases yet</Trans> : last ? `${count} · ${when(last)}` : count}
          </span>
          <Button
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() => void run()}
            title={
              data.cases
                ? t`Uses your agents' plans. Servers and hooks are off, so nothing is sent.`
                : t`Writes one case for each skill, then runs them. Uses your agents' plans. Servers and hooks are off, so nothing is sent.`
            }
            data-testid="plugin-tests-run"
          >
            {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
            {busy ? <Trans>Running</Trans> : <Trans>Run</Trans>}
          </Button>
        </span>
      }
    >
      <div className="flex flex-col gap-2">
        {problem && <Refused>{problem}</Refused>}
        {data.results.length > 0 && (
          <div className="overflow-x-auto rounded-md border" data-testid="plugin-tests">
            <div className={`${GRID} min-h-[32px] text-xs text-muted-foreground`}>
              <span />
              <span>
                <Trans>With the plugin</Trans>
              </span>
              <span>
                <Trans>Without it</Trans>
              </span>
              <span />
            </div>
            {data.results.map((test) => (
              <TestRow key={test.target} test={test} />
            ))}
          </div>
        )}
      </div>
    </Section>
  );
}
