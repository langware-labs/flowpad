import { i18n } from '@lingui/core';
import { t } from '@lingui/core/macro';
import { Trans } from '@lingui/react/macro';
import { Check, ChevronDown, Circle, ExternalLink, Loader2, MoreHorizontal, Tag, X } from 'lucide-react';
import { useState } from 'react';
import {
  AgentPlugin,
  downloadFile,
  fsManager,
  type PluginPlaceId,
  type PluginRelease,
  type PluginReleasePlace,
  type PluginReleaseStep,
  type PluginView,
} from '@sdk';

import { StatePill } from '@src/components/items/ItemCard';
import { Button } from '@src/components/ui/button';
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from '@src/components/ui/dropdown-menu';
import { InputDialog } from '@src/components/ui/input-dialog';
import { ScreenLoading } from '@src/components/ui/screen-loading';
import { describeApiError } from '@src/lib/error-message';
import { openExternal } from '@src/lib/open-external';
import { cn } from '@src/lib/utils';
import { LOCAL_COMPUTE_NODE } from '@src/navigation/asset-doc-types';
import { useDockNavigation } from '@src/navigation/useDockNavigation';
import { notify } from '@src/notifications';

import {
  byUrgency,
  dayOf,
  isProblem,
  LIVE,
  placeName,
  placePill,
  PlaceIcon,
  placeWords,
  refusalWords,
  stoppedWords,
  when,
} from './plugin-words';
import { Section } from './plugin-ui';
import { usePeopleUsing, usePluginReleases, useRefreshPlugin } from './use-plugin';
import { WithdrawDialog } from './WithdrawDialog';

/** The newest version and how each place is doing, then the versions before it. */
export function PluginReleases({ projectId, plugin }: { projectId: string; plugin: PluginView }) {
  const { data: releases } = usePluginReleases(plugin.id);
  if (!releases) return <ScreenLoading />;
  const [newest, ...earlier] = releases;
  if (!newest) {
    return (
      <div className="flex flex-col items-center gap-2 py-10 text-center" data-testid="plugin-no-releases">
        <Tag className="h-6 w-6 text-muted-foreground" />
        <p className="text-sm font-medium">
          <Trans>Nothing is released yet</Trans>
        </p>
        <p className="max-w-md text-sm text-muted-foreground">
          <Trans>A release writes the plugin for each agent, and gives people a version they can install.</Trans>
        </p>
      </div>
    );
  }
  // The version people had while the newest one is still going out.
  const live = newest.running ? earlier.find((r) => !r.withdrawn)?.version : undefined;
  return (
    <>
      <Newest projectId={projectId} plugin={plugin} release={newest} canWithdraw={earlier.length > 0} />
      {earlier.length > 0 && (
        <Section title={<Trans>Earlier</Trans>}>
          <ul className="flex flex-col divide-y rounded-md border" data-testid="plugin-earlier">
            {earlier.map((r) => (
              <Earlier key={r.version} release={r} live={r.version === live} />
            ))}
          </ul>
        </Section>
      )}
    </>
  );
}

function Earlier({ release, live }: { release: PluginRelease; live: boolean }) {
  const page = release.places.find((p) => p.id === 'github')?.url;
  const day = dayOf(release.released_at);
  return (
    <li className="flex items-center gap-3 px-3 py-3" data-testid={`plugin-release-${release.version}`}>
      <Tag className="h-4 w-4 shrink-0 text-muted-foreground" />
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-2 text-sm font-medium">
          {release.version}
          {live && <StatePill state="running" label={i18n._(LIVE)} />}
          {release.withdrawn && <StatePill state="off" label={t`Withdrawn`} />}
        </span>
        <span className="block truncate text-xs text-muted-foreground" title={release.notes}>
          {day && `${day} · `}
          <bdi>{release.withdrawn || release.notes.split('\n')[0]}</bdi>
        </span>
      </span>
      {page && (
        <DropdownMenu modal={false}>
          <DropdownMenuTrigger asChild>
            <Button
              variant="ghost"
              size="icon"
              className="h-8 w-8 text-muted-foreground"
              aria-label={t`More`}
              title={t`More`}
            >
              <MoreHorizontal className="h-4 w-4" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuItem onSelect={() => openExternal(page)}>
              <ExternalLink />
              <Trans>Open on GitHub</Trans>
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
      )}
    </li>
  );
}

function Newest({
  projectId,
  plugin,
  release,
  canWithdraw,
}: {
  projectId: string;
  plugin: PluginView;
  release: PluginRelease;
  canWithdraw: boolean;
}) {
  const refresh = useRefreshPlugin(projectId, plugin.id);
  const [busy, setBusy] = useState(false);
  const [withdrawing, setWithdrawing] = useState(false);
  const { data: people } = usePeopleUsing(
    plugin.id,
    release.places.some((p) => p.id === 'flowpad' && p.state === 'live'),
  );
  const act = async (run: () => Promise<unknown>, failure: string) => {
    setBusy(true);
    try {
      await run();
    } catch (error) {
      const { code, message } = describeApiError(error);
      notify.error({ title: failure, message: refusalWords(code, message), forceToast: true });
    } finally {
      await refresh();
      setBusy(false);
    }
  };

  const stopped = !release.running && !!(release.error || release.error_code);
  const going = release.running || stopped;
  const broken = release.places.some(isProblem);
  const liveIn = release.places.filter((p) => p.state === 'live').length;
  const by = release.author ? ' ' + t`by ${release.author}` : '';
  const at = when(release.released_at) || t`just now`;

  return (
    <section className="rounded-md border" data-testid={`plugin-release-${release.version}`}>
      <div className="flex items-center gap-3 px-3 py-3">
        <span className="min-w-0 flex-1">
          <span className="flex items-center gap-2 text-sm font-semibold">
            {release.version}
            {stopped ? (
              <StatePill state="attention" label={t`Stopped`} />
            ) : broken ? (
              <StatePill state="attention" label={t`Live in ${liveIn} of ${release.places.length}`} />
            ) : (
              !going && <StatePill state="running" label={i18n._(LIVE)} />
            )}
          </span>
          <span className="block text-xs text-muted-foreground">
            {going ? t`Started ${at}` : capital(at)}
            {by}
            {release.same_as && ` · ${t`the same as ${release.same_as}`}`}
          </span>
        </span>
        {stopped ? (
          <Button
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() => void act(() => AgentPlugin.retry(plugin.id, release.version), t`Could not go on`)}
            data-testid="plugin-release-continue"
          >
            <Trans>Try again</Trans>
          </Button>
        ) : (
          !going &&
          canWithdraw &&
          !release.withdraws && (
            <Button size="sm" variant="ghost" onClick={() => setWithdrawing(true)} data-testid="plugin-withdraw">
              <Trans>Withdraw</Trans>
            </Button>
          )
        )}
      </div>
      {going ? (
        <Steps release={release} />
      ) : (
        <ul className="flex flex-col divide-y border-t">
          {byUrgency(release.places).map((place) => (
            <PlaceRow
              key={place.id}
              plugin={plugin}
              release={release}
              place={place}
              calm={!broken && !release.withdraws}
              people={people}
              busy={busy}
              act={act}
              projectId={projectId}
            />
          ))}
        </ul>
      )}
      {withdrawing && (
        <WithdrawDialog
          pluginId={plugin.id}
          release={release}
          onClose={() => setWithdrawing(false)}
          onStarted={() => void refresh()}
        />
      )}
    </section>
  );
}

const capital = (text: string) => text.charAt(0).toLocaleUpperCase() + text.slice(1);

/** What a release does, one after the other, and where it stopped. */
function Steps({ release }: { release: PluginRelease }) {
  const steps: PluginReleaseStep[] = ['checked', 'written', ...release.places.map((p) => p.id)];
  const at = steps.find((s) => !release.steps.includes(s));
  const github = release.places.find((p) => p.id === 'github');
  const name = (step: PluginReleaseStep) =>
    step === 'checked' ? t`Checked again` : step === 'written' ? t`Files written for each agent` : placeName(step);
  const detail = (step: PluginReleaseStep) => {
    if (step === 'written' && release.left_out.length)
      return t`Left out: ${release.left_out.join(', ')}, and the ids Flowpad keeps in the skills`;
    if (step === 'github' && github?.facts.tag)
      return github.facts.repo ? t`Tag ${github.facts.tag} on ${github.facts.repo}` : t`Tag ${github.facts.tag}`;
    return '';
  };
  return (
    <ul className="flex flex-col divide-y border-t" data-testid="plugin-release-steps">
      {steps.map((step) => {
        const done = release.steps.includes(step);
        const here = step === at;
        const state = done ? 'done' : !here ? 'next' : release.running ? 'running' : 'stopped';
        const { Icon, tone } = {
          done: { Icon: Check, tone: 'text-emerald-400' },
          running: { Icon: Loader2, tone: 'animate-spin text-amber-500' },
          stopped: { Icon: X, tone: 'text-red-500' },
          next: { Icon: Circle, tone: 'text-muted-foreground' },
        }[state];
        const more = state === 'stopped' ? stoppedWords(release) : done ? detail(step) : '';
        return (
          <li
            key={step}
            className={cn('flex gap-3 px-3 py-2', state === 'stopped' && 'border-l-2 border-red-500 bg-red-500/15')}
            data-testid={`plugin-step-${step}`}
            data-state={state}
          >
            <span className="mt-0.5 shrink-0">
              <Icon className={cn('size-4', tone)} />
            </span>
            <div className="min-w-0 flex-1">
              <div className="text-sm font-medium">{name(step)}</div>
              {more && <div className="break-words text-xs text-muted-foreground">{more}</div>}
            </div>
          </li>
        );
      })}
    </ul>
  );
}

function PlaceRow({
  projectId,
  plugin,
  release,
  place,
  calm,
  people,
  busy,
  act,
}: {
  projectId: string;
  plugin: PluginView;
  release: PluginRelease;
  place: PluginReleasePlace;
  /** Nothing is wrong with this version, so there is room for what is only good to know. */
  calm: boolean;
  people: number | null | undefined;
  busy: boolean;
  act: (run: () => Promise<unknown>, failure: string) => Promise<void>;
}) {
  const { navigation } = useDockNavigation();
  const [refusing, setRefusing] = useState(false);
  const id: PluginPlaceId = place.id;
  const problem = isProblem(place);
  const sub =
    place.code === 'tag' && calm
      ? `${placeWords(place, release, people)}. ${t`GitHub does not say how many use it.`}`
      : placeWords(place, release, people);
  const mark = (live: boolean, reason = '') =>
    act(() => AgentPlugin.mark(plugin.id, release.version, id, live, reason), t`Could not save it`);
  const retry = () => act(() => AgentPlugin.retry(plugin.id, release.version, id), t`Could not try again`);
  const downloadAndOpen = () =>
    act(
      async () => {
        const { path, name } = await AgentPlugin.package(plugin.id, release.version);
        downloadFile({ name, content: (await fsManager.download(LOCAL_COMPUTE_NODE, path, { asBlob: true })) as Blob });
        openExternal(place.url);
      },
      t`Could not make the file`,
    );
  // A directory answers a person, not Flowpad: whoever sees its page says it here.
  const answered = place.state === 'scanning' || place.code === 'submit';

  return (
    <li
      className={cn('flex items-center gap-3 px-3 py-3', problem && 'border-l-2 border-red-500 bg-red-500/15')}
      data-testid={`plugin-place-${id}`}
      data-state={place.state}
    >
      <PlaceIcon id={id} />
      <span className="min-w-0 flex-1">
        <span className="flex items-center gap-2 text-sm font-medium">
          {placeName(id)}
          <StatePill {...placePill(place)} />
        </span>
        <span className="block text-xs text-muted-foreground">{sub}</span>
      </span>
      <span className="flex shrink-0 items-center gap-1">
        {problem && place.url && (
          <Button size="sm" variant="ghost" onClick={() => openExternal(place.url)} data-testid="plugin-place-report">
            <ExternalLink className="h-3.5 w-3.5" />
            <Trans>See its report</Trans>
          </Button>
        )}
        {place.code === 'submit' && (
          <Button size="sm" variant="outline" onClick={() => openExternal(place.url)} data-testid="plugin-place-submit">
            <ExternalLink className="h-3.5 w-3.5" />
            <Trans>Open its form</Trans>
          </Button>
        )}
        {place.code === 'merge_install_files' && (
          <Button size="sm" variant="outline" onClick={() => openExternal(place.url)}>
            <ExternalLink className="h-3.5 w-3.5" />
            <Trans>Open on GitHub</Trans>
          </Button>
        )}
        {place.code === 'upload' && (
          <Button
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() => void downloadAndOpen()}
            data-testid="plugin-place-upload"
          >
            <ExternalLink className="h-3.5 w-3.5" />
            <Trans>Download and open</Trans>
          </Button>
        )}
        {(problem || ['merge_install_files', 'sign_in', 'share_project', 'no_answer'].includes(place.code)) && (
          <Button
            size="sm"
            variant="outline"
            disabled={busy}
            onClick={() => void retry()}
            data-testid="plugin-place-retry"
          >
            <Trans>Try again</Trans>
          </Button>
        )}
        {answered && (
          <DropdownMenu modal={false}>
            <DropdownMenuTrigger asChild>
              <Button size="sm" variant="outline" disabled={busy} data-testid="plugin-place-mark">
                <Trans>Mark as live</Trans>
                <ChevronDown className="h-3 w-3" />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="end">
              <DropdownMenuItem onSelect={() => void mark(true)} data-testid="plugin-place-mark-live">
                {i18n._(LIVE)}
              </DropdownMenuItem>
              <DropdownMenuItem onSelect={() => setRefusing(true)} data-testid="plugin-place-mark-refused">
                <Trans>Not accepted…</Trans>
              </DropdownMenuItem>
              {place.url && (
                <DropdownMenuItem
                  onSelect={() => (place.code === 'in_review' ? void downloadAndOpen() : openExternal(place.url))}
                >
                  <ExternalLink />
                  {place.code === 'in_review' ? <Trans>Download and open again</Trans> : <Trans>Open its page</Trans>}
                </DropdownMenuItem>
              )}
            </DropdownMenuContent>
          </DropdownMenu>
        )}
        {id === 'flowpad' && place.state === 'live' && !release.withdraws && calm && (
          <Button
            size="sm"
            variant="outline"
            onClick={() => navigation.openDiscoverAsset(`${AgentPlugin.type}-${plugin.id}`, projectId)}
            data-testid="plugin-place-page"
          >
            <Trans>See its page</Trans>
          </Button>
        )}
      </span>
      <InputDialog
        open={refusing}
        onOpenChange={setRefusing}
        title={t`What did it say?`}
        description={t`It stays beside ${release.version}, so everyone on the project knows what to change.`}
        confirmLabel={t`Save`}
        cancelLabel={t`Cancel`}
        multiline
        onConfirm={(reason) => void mark(false, reason)}
        testId="plugin-refused-reason"
      />
    </li>
  );
}
