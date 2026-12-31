import {
  createContext,
  lazy,
  memo,
  type ReactNode,
  Suspense,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
} from 'react';
import { useLingui } from '@lingui/react/macro';
import { create } from 'zustand';
import {
  type ConnectionSpec,
  dataContext,
  type DataDriver,
  type DataSource,
  NeedsYouMark,
  type UserWarning,
} from '@sdk';
import { LazyAsset } from '@sdk/lazy';
import { useAfterPrimaryContent } from '@sdk/react/primary-content';
import { useWarnings } from '@sdk/react/hooks';
import { useLazyAsset } from '@sdk/react/hooks/useLazyAsset';
import { useNow } from '@src/components/calendar-view/use-calendar';
import { pullNow } from '@src/components/data-sources/source-pull';
import { sourcesQuery, useSourceSpecs } from '@src/components/data-sources/use-source-specs';
import { useMarksRead } from '@src/components/needs-you/use-marks';
import { useProviderSignIn } from '@src/components/oauth/use-provider-sign-in';
import { useSetupIncompleteWarning } from '@src/components/setup-incomplete/use-setup-incomplete-warning';
import { openSourceSetup } from '@src/components/setup-wizard/source-setup-store';
import { useAutomations, useRunOnce } from '@src/hooks/automations/useAutomations';
import { useEntitiesQuery } from '@src/hooks/entity-hooks';
import { useContext as useAppContext } from '@src/hooks/useContext';
import { errorMessage } from '@src/lib/error-message';
import { useDockNavigation } from '@src/navigation';
import { DockPointer } from '@src/navigation/DockPointer';
import { diagnoseAndFix, notificationText, runAction, useAlertStore, useDiagnosisLinks } from '@src/notifications';
import { type AppError, type Fix, isInformational } from './app-error';
import { errorsOf } from './errors-of';
import { useWarningAction } from './use-warning-action';

const DataSourceDialog = lazy(() =>
  import('@src/components/data-sources/DataSourceDialog').then((m) => ({ default: m.DataSourceDialog })),
);

/** Automations are asked for this often by the footer; their own page asks more often, for the same answer. */
const AUTOMATIONS_POLL_MS = 60_000;

/** What the app cannot do now, as its window worked it out. */
interface Known {
  /** False until it is: a place then says what it knows by itself. */
  ready: boolean;
  errors: AppError[];
  /** Nothing broken: an update, something to tidy. Below the errors, not counted. */
  updates: UserWarning[];
}

/** What is being done about an error, by its key. */
interface Doing {
  /** `sign-in` waits for the person in another window, and can be called off. */
  busy: ReadonlyMap<string, Fix>;
  /** What the last try said. */
  said: Readonly<Record<string, string>>;
}

export interface Errors extends Known, Doing {
  /** What a page tried and could not do: it stays until it is done, or dismissed. */
  tell: (error: AppError) => void;
  run: (error: AppError, fix: Fix) => Promise<void>;
  cancel: () => void;
  dismiss: (error: AppError) => Promise<void>;
}

const NOTHING: Known = { ready: false, errors: [], updates: [] };
const nothing = async () => {};
const ErrorsContext = createContext<Errors>({
  ...NOTHING,
  busy: new Map(),
  said: {},
  tell: () => {},
  run: nothing,
  cancel: () => {},
  dismiss: nothing,
});

/** Every error of the app, and what can be done about each (`docs/errors.md`). */
export const useErrors = (): Errors => useContext(ErrorsContext);

/** A condition put off is hidden until it says something else — another project, another count — so its text is the
 *  key, not only its id. */
const saidBy = (w: UserWarning) => `${w.id}\n${w.message}\n${w.description ?? ''}`;
const usePutOffWarnings = create<{ texts: ReadonlyMap<string, string>; putOff: (warning: UserWarning) => void }>(
  (set) => ({
    texts: new Map(),
    putOff: (warning) => set((s) => ({ texts: new Map(s.texts).set(warning.id, saidBy(warning)) })),
  }),
);

/**
 * Works the errors out ONCE for the window, beside the page and after what the page itself needs, and does what fixes
 * them: a sign-in waited for in one card is waited for in every other, also after the card is closed.
 */
export function ErrorsProvider({ children }: { children: ReactNode }) {
  const { t } = useLingui();
  const [known, publish] = useState(NOTHING);
  const [tried, setTried] = useState<AppError[]>([]);
  const [busy, setBusy] = useState<ReadonlyMap<string, Fix>>(new Map());
  const [said, setSaid] = useState<Readonly<Record<string, string>>>({});
  const [editing, setEditing] = useState<{ source: DataSource; key: string; was: string } | null>(null);
  const started = useAfterPrimaryContent();
  const { navigation } = useDockNavigation();
  const runOnce = useRunOnce().mutateAsync;
  const doWarning = useWarningAction();

  const say = useCallback((key: string, text = '') => {
    setSaid((all) => {
      const next = { ...all };
      if (text) next[key] = text;
      else delete next[key];
      return next;
    });
  }, []);
  const done = useCallback((key: string) => {
    setBusy((now) => {
      const next = new Map(now);
      return next.delete(key) ? next : now;
    });
  }, []);

  const tell = useCallback(
    (error: AppError) => setTried((all) => [...all.filter((e) => e.key !== error.key), error]),
    [],
  );
  const forget = useCallback(
    (key: string) => setTried((all) => (all.some((e) => e.key === key) ? all.filter((e) => e.key !== key) : all)),
    [],
  );

  // The one sign-in under way.
  const [signIn, setSignIn] = useState<{ key: string; to: Extract<Fix['run'], { kind: 'sign-in' }> } | null>(null);
  const ended = useCallback(
    (key: string | undefined, text?: string) => {
      if (!key) return;
      setSignIn(null);
      done(key);
      say(key, text);
    },
    [done, say],
  );
  const flow = useProviderSignIn(signIn?.to.provider ?? '', {
    group: signIn?.to.group,
    account: signIn?.to.account,
    scopes: signIn?.to.scopes,
    source: signIn?.to.source?.id,
    // It refused the one held.
    reauthorize: true,
    // Signed in is not fixed yet: the source that needed it says whether it reads now.
    onGranted: () => {
      if (!signIn) return;
      const { key, to } = signIn;
      (to.source?.verify() ?? Promise.resolve({ ready: true, detail: '' })).then(
        ({ ready, detail }) => ended(key, ready ? '' : t`Signed in, and still refused: ${detail}`),
        (e: unknown) => ended(key, errorMessage(e, String(e))),
      );
    },
    onNotFinished: () => ended(signIn?.key, t`The sign-in did not finish.`),
    onError: (e) => ended(signIn?.key, errorMessage(e, t`Could not start the sign-in.`)),
  });
  const open = useRef(flow.signIn);
  open.current = flow.signIn;
  useEffect(() => {
    if (signIn) void open.current();
  }, [signIn]);

  // An error that is gone is not being fixed any more, and what a try said of it is over.
  const { ready, errors } = known;
  const live = useRef<ReadonlySet<string>>(new Set());
  useEffect(() => {
    if (!ready) return;
    const now = new Set(errors.map((e) => e.key));
    const gone = [...live.current].filter((key) => !now.has(key));
    live.current = now;
    for (const key of gone) if (key === signIn?.key) ended(key);
    if (gone.length)
      setSaid((all) =>
        gone.some((key) => key in all)
          ? Object.fromEntries(Object.entries(all).filter(([key]) => !gone.includes(key)))
          : all,
      );
  }, [ready, errors, signIn, ended]);

  /** The settings were closed: changed ones are checked at once. */
  const edited = useCallback(async () => {
    setEditing(null);
    if (!editing || JSON.stringify(editing.source.config) === editing.was) return;
    try {
      const { ready: works } = await editing.source.verify();
      say(editing.key, works ? '' : t`Checked with the new settings: still the same.`);
    } catch (e) {
      say(editing.key, errorMessage(e, String(e)));
    }
  }, [editing, say, t]);

  const run = useCallback(
    async (error: AppError, fix: Fix): Promise<void> => {
      const { key } = error;
      const { run: how } = fix;
      say(key);
      setBusy((now) => new Map(now).set(key, fix));
      if (how.kind === 'sign-in') return setSignIn({ key, to: how });
      const same = t`Tried just now: still the same.`;
      try {
        if (how.kind === 'setup') openSourceSetup(how.source);
        else if (how.kind === 'settings')
          setEditing({ source: how.source, key, was: JSON.stringify(how.source.config) });
        else if (how.kind === 'verify') say(key, (await how.source.verify()).ready ? '' : same);
        else if (how.kind === 'pull') {
          const { ok, text } = await pullNow(how.source);
          say(key, ok ? '' : text);
        } else if (how.kind === 'automation' && how.open)
          navigation.openDock(DockPointer.forAutomations({ trigger: how.automation.id }));
        else if (how.kind === 'automation')
          await runOnce({ triggerId: how.automation.id, source: how.automation.source });
        else if (how.kind === 'answer') {
          const { item_id: item, answer, series } = how.held;
          say(key, (await how.source.answerItem(item, answer, !!series)).status === 'held' ? same : '');
        } else if (how.kind === 'diagnose')
          await diagnoseAndFix(
            notificationText(error.details),
            error.details.level === 'warning' ? 'warning' : 'error',
            key,
          );
        else if (how.kind === 'warning') await doWarning(how.warning);
        else if (how.kind === 'alert') runAction(how.alert.actions![how.action], how.alert.id);
        else if (how.kind === 'again') {
          await how.work();
          forget(key);
        }
      } catch (e) {
        say(key, errorMessage(e, String(e)));
      } finally {
        done(key);
      }
    },
    [say, done, forget, navigation, runOnce, doWarning, t],
  );

  const { cancel: stopWaiting } = flow;
  const cancel = useCallback(() => {
    stopWaiting();
    ended(signIn?.key);
  }, [stopWaiting, ended, signIn]);

  const dismiss = useCallback(
    async ({ key, dismiss: off }: AppError): Promise<void> => {
      try {
        await Promise.all([
          ...(off?.marks ?? []).map(([target, basis]) => NeedsYouMark.hide(target, basis)),
          ...(off?.answers ?? []).map(({ source, item }) => source.dropAnswer(item)),
        ]);
        if (off?.alert) useAlertStore.getState().dismiss(off.alert);
        if (off?.warning) usePutOffWarnings.getState().putOff(off.warning);
        forget(key);
        say(key);
      } catch (e) {
        say(key, errorMessage(e, String(e)));
      }
    },
    [say, forget],
  );

  const value = useMemo(
    () => ({
      ...known,
      errors: tried.length ? [...tried, ...known.errors] : known.errors,
      busy,
      said,
      tell,
      run,
      cancel,
      dismiss,
    }),
    [known, tried, busy, said, tell, run, cancel, dismiss],
  );
  return (
    <ErrorsContext.Provider value={value}>
      {started && (dataContext.caps.localFiles ? <AppErrors publish={publish} /> : <LoggedErrors publish={publish} />)}
      {children}
      {editing && (
        <Suspense fallback={null}>
          <DataSourceDialog open onOpenChange={(next: boolean) => !next && void edited()} editing={editing.source} />
        </Suspense>
      )}
    </ErrorsContext.Provider>
  );
}

/** What was logged and what the app says of itself, as long as the person did not put it off or settle it. */
function useSaid() {
  const { warnings: derived } = useWarnings();
  const setup = useSetupIncompleteWarning();
  const texts = usePutOffWarnings((s) => s.texts);
  const logged = useAlertStore((s) => s.alerts);
  const { links, done } = useDiagnosisLinks();
  return useMemo(() => {
    /** Its diagnosis was marked Done in the conversation: the entry it started from is settled. */
    const settled = (key: string) => done.includes(links[key] ?? '');
    return {
      alerts: logged.filter((a) => !settled(a.id)),
      warnings: [...derived, ...(setup ? [setup] : [])].filter((w) => texts.get(w.id) !== saidBy(w) && !settled(w.id)),
    };
  }, [derived, setup, texts, logged, links, done]);
}

const NO_SOURCES: DataSource[] = [];
const NO_CONNECTIONS: ConnectionSpec[] = [];
const NO_DRIVER = (): DataDriver | undefined => undefined;

const AppErrors = memo(function AppErrors({ publish }: { publish: (known: Known) => void }) {
  const { i18n } = useLingui();
  const now = useNow();
  const { marks, read } = useMarksRead();
  const { localUser } = useAppContext();
  const { alerts, warnings } = useSaid();
  const { specFor } = useSourceSpecs();
  const { data: sources = NO_SOURCES } = useEntitiesQuery<DataSource>(sourcesQuery);
  const { data: connections } = useLazyAsset(LazyAsset.Connections, {}, { priority: 'background' });
  const { data: automations } = useAutomations({ poll: AUTOMATIONS_POLL_MS });
  const userId = localUser?.id ?? '';
  useEffect(() => {
    // Not before the dismissals: a dismissed error is never counted, not even for a moment.
    if (!read) return;
    const errors = errorsOf({
      sources,
      specFor,
      connections: connections ?? NO_CONNECTIONS,
      automations: automations ?? [],
      alerts,
      warnings,
      marks,
      userId,
      now,
    });
    publish({ ready: true, errors, updates: warnings.filter(isInformational) });
  }, [publish, sources, specFor, connections, automations, alerts, warnings, marks, read, userId, now, i18n.locale]);
  return null;
});

/** On the hub: what was logged there. Its pages say the rest where it happens. */
const LoggedErrors = memo(function LoggedErrors({ publish }: { publish: (known: Known) => void }) {
  const { i18n } = useLingui();
  const now = useNow();
  const { alerts, warnings } = useSaid();
  useEffect(() => {
    const errors = errorsOf({
      sources: NO_SOURCES,
      specFor: NO_DRIVER,
      connections: NO_CONNECTIONS,
      automations: [],
      alerts,
      warnings,
      marks: null,
      userId: '',
      now,
    });
    publish({ ready: false, errors, updates: warnings.filter(isInformational) });
  }, [publish, alerts, warnings, now, i18n.locale]);
  return null;
});
