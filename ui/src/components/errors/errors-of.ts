import { i18n } from '@lingui/core';
import { msg } from '@lingui/core/macro';
import {
  type AutomationSummary,
  ConnectionKind,
  type ConnectionSpec,
  ConnectionState,
  type DataDriver,
  type DataSource,
  type HeldAnswer,
  User,
  type UserWarning,
  WARNING_IDS,
} from '@sdk';
import { dayAndTime, dayOf, formatter } from '@src/components/calendar-view/calendar-entries';
import { isBrowserError } from '@src/components/data-sources/channel-browser';
import { attentionReason, attentionText, ownWords } from '@src/components/data-sources/source-attention';
import { readsThroughBrowser } from '@src/components/data-sources/use-source-specs';
import type { Marks } from '@src/components/needs-you/use-marks';
import type { NotificationData } from '@src/notifications';
import { type AppError, errorAt, type Fix, isInformational, type Place, placeOf, type Shown } from './app-error';

/** A sign-in, as its list or its page knows it. */
export type SignIn = Pick<
  ConnectionSpec,
  'kind' | 'provider' | 'group' | 'account_key' | 'identity' | 'display_name' | 'state'
> &
  Partial<Pick<ConnectionSpec, 'detail' | 'scopes'>>;

/** What the app already knows of what does not work. */
export interface Known {
  sources: DataSource[];
  specFor: (provider: string) => DataDriver | undefined;
  connections: SignIn[];
  automations: AutomationSummary[];
  alerts: NotificationData[];
  warnings: UserWarning[];
  /** What the person put off; null where nothing is kept (the hub), so nothing is dismissed there. */
  marks: Marks | null;
  /** Whose sign-ins they are. */
  userId: string;
  now: Date;
}

const time = (at: string) => new Date(at).getTime();
const latest = (ats: (string | null | undefined)[]) =>
  ats.filter((at): at is string => !!at).sort((a, b) => time(b) - time(a))[0];
const nameOf = (source: DataSource) => source.name || source.provider;
/** A failure's words without what changes from run to run (a time, an id), so the same one stays put off. */
const signature = (text: string) => text.replace(/[0-9a-f-]{8,}|\d+/gi, '#').slice(0, 200);

/** What is wrong with one source, and what fixes it. */
interface Problem {
  tone: AppError['tone'];
  /** Several sources with one cause are one error. */
  cause?: string;
  chip: string;
  line?: string;
  title: (name: string) => string;
  why?: string;
  fixes: Fix[];
  /** While this stays the reason, a dismissal holds. */
  basis: string;
  /** The browser it reads through is what is wrong. */
  browser?: boolean;
  signIn?: { provider: string; group: string; account: string; title: string; scopes: string[] };
}

/** What a stopped source's error code means to a person; any other is the source's own words. */
const STOPPED: Partial<Record<string, () => Pick<Problem, 'chip' | 'line' | 'why'>>> = {
  access_denied: () => ({ chip: i18n._(msg`Refused`), why: i18n._(msg`It refused Flowpad`) }),
  rejected: () => ({ chip: i18n._(msg`Refused`), why: i18n._(msg`It did not take what Flowpad asked for`) }),
  not_found: () => ({ chip: i18n._(msg`Not found`), why: i18n._(msg`What it reads is not there`) }),
};
const AT_ADDRESS: typeof STOPPED = {
  access_denied: () => ({
    chip: i18n._(msg`Refused`),
    line: i18n._(msg`Address refused`),
    why: i18n._(msg`Its address refused Flowpad`),
  }),
  not_found: () => ({
    chip: i18n._(msg`Not found`),
    line: i18n._(msg`Address not found`),
    why: i18n._(msg`Nothing answers at its address`),
  }),
};

const cannotBeRead = (name: string) => i18n._(msg`${name} cannot be read`);
const notSetUp = (name: string) => i18n._(msg`${name} is not set up`);
const diagnose = (): Fix => ({ label: i18n._(msg`Diagnose & fix`), run: { kind: 'diagnose' } });

/** What a person must fix on `source`; null while it reads, waits to try again by itself, or is paused. */
export function problemOf(source: DataSource, spec?: DataDriver): Problem | null {
  const reason = attentionReason(source);
  if (!reason || reason.kind === 'paused' || reason.kind === 'retrying') return null;
  const at = (label: string, kind: 'setup' | 'verify' | 'pull' | 'settings'): Fix => ({
    label,
    run: { kind, source },
  });
  const words = attentionText(reason);
  const tryAgain = at(i18n._(msg`Try again`), 'verify');

  if (reason.kind === 'setup') {
    const need = reason.need;
    if (need?.name && need.state !== 'missing' && need.state !== 'choose_account') {
      const { name: provider, group = '', scopes = [] } = need;
      const title = need.title || provider;
      return {
        tone: 'red',
        chip: i18n._(msg`Signed out`),
        title: (name) => i18n._(msg`${name} is signed out`),
        fixes: [
          {
            label: i18n._(msg`Reconnect`),
            waits: i18n._(msg`Waiting for ${title}…`),
            run: { kind: 'sign-in', provider, group, account: source.connection_account, source, scopes },
          },
        ],
        basis: ['signed_out', ...[...scopes].sort()].join(' '),
        signIn: { provider, group, account: source.connection_account || '', title, scopes },
      };
    }
    const refused = (source.setup_needs ?? []).some((n) => n.state === 'refused');
    return {
      tone: refused ? 'red' : 'yellow',
      chip: refused ? i18n._(msg`Refused`) : i18n._(msg`Not set up`),
      title: refused ? cannotBeRead : notSetUp,
      why: words,
      fixes: [at(i18n._(msg`Set up`), 'setup'), at(i18n._(msg`Verify`), 'verify')],
      basis: refused ? 'refused' : 'setup',
    };
  }
  if (reason.kind === 'unresolved')
    return {
      tone: 'yellow',
      chip: i18n._(msg`Not checked`),
      title: notSetUp,
      why: words,
      fixes: [at(i18n._(msg`Verify`), 'verify')],
      basis: 'unresolved',
    };
  if (reason.kind === 'held')
    return {
      tone: 'yellow',
      chip: i18n._(msg`Needs you`),
      title: (name) => i18n._(msg`${name} waits for you`),
      why: words,
      fixes: [at(i18n._(msg`Pull`), 'pull')],
      basis: signature(source.error_detail || 'held'),
    };

  const code = source.error_code || '';
  if (code === 'unknown_provider')
    return {
      tone: 'red',
      cause: `driver/${source.provider}`,
      chip: i18n._(msg`No driver`),
      title: cannotBeRead,
      why: i18n._(msg`Its driver, ${source.provider}, is not installed`),
      fixes: [diagnose(), tryAgain],
      basis: code,
    };
  const otherAccount = code === 'account_changed';
  if (isBrowserError(code) && (!otherAccount || readsThroughBrowser(spec, source.config)))
    return {
      tone: 'red',
      chip: otherAccount
        ? i18n._(msg`Other account`)
        : code === 'browser_signed_out'
          ? i18n._(msg`Signed out`)
          : i18n._(msg`Needs a browser`),
      title: cannotBeRead,
      why: ownWords(source.error_detail),
      fixes: [tryAgain],
      basis: code,
      browser: true,
    };
  // Where it reads is the person's to change only when its driver says which setting that is.
  const address = Object.values(spec?.config ?? {}).some((field) => field.address);
  const said = (address && AT_ADDRESS[code]) || STOPPED[code];
  return {
    tone: 'red',
    ...(said ? said() : { chip: i18n._(msg`Stopped`), why: ownWords(source.error_detail) || words }),
    title: cannotBeRead,
    fixes: said
      ? [at(address ? i18n._(msg`Change address`) : i18n._(msg`Change settings`), 'settings'), tryAgain]
      : [diagnose(), tryAgain],
    basis: code || signature(source.error_detail || 'stopped'),
  };
}

const answered = (held: HeldAnswer): string =>
  ({ accepted: i18n._(msg`Yes`), declined: i18n._(msg`No`), maybe: i18n._(msg`Maybe`) })[held.answer];

/** An answer goes by itself after the next good read: one given before the calendar last worked is on its way. */
export const isOnItsWay = (source: DataSource, held: HeldAnswer): boolean =>
  !!held.sends_itself &&
  !attentionReason(source) &&
  time(held.at) < time(latest([source.verified_at, source.last_synced_at]) ?? held.at);

/** The place of an answer: of one event, or once for all the dates of a repeating one. */
const heldAt = (source: DataSource, held: HeldAnswer) => placeOf.answer(source.id, held.series || held.item_id);

/** What became of the answer pressed on an event: null when none is held, its error, or on its way (no error). */
export function heldFor(
  errors: AppError[],
  source: DataSource | undefined,
  entry: { id: string; data: { series?: string | null } },
): { problem?: Shown } | null {
  const held = source?.held_answers?.find((h) => (h.series ? h.series === entry.data.series : h.item_id === entry.id));
  return held ? { problem: errorAt(errors, heldAt(source!, held)) ?? undefined } : null;
}

/** Something a person pressed on `name` (an answer, a reply) that did not go through; `work` tries it again. */
export function triedError(
  item: string,
  { name, what, text, work }: { name: string; what?: string; text: string; work: () => Promise<unknown> },
): AppError {
  const key = placeOf.tried(item);
  const words = what ? i18n._(msg`${what} not sent`) : i18n._(msg`Not saved`);
  return {
    key,
    tone: 'red',
    places: { [key]: words },
    name,
    line: words,
    title: what ? i18n._(msg`Your ${what} to ${name} was not sent`) : i18n._(msg`${name} is still on the list`),
    why: text,
    waiting: [],
    fixes: [{ label: i18n._(msg`Try again`), run: { kind: 'again', work } }],
    dismiss: {},
    dismissed: false,
    listed: true,
    details: {
      id: key,
      level: 'error',
      title: name,
      message: text,
      detail: { response: { message: text }, lastAt: Date.now() },
      timestamp: Date.now(),
    },
  };
}

/** Every error of the app, one per cause, the broken ones first. */
export function errorsOf({
  sources,
  specFor,
  connections,
  automations,
  alerts,
  warnings,
  marks,
  userId,
  now,
}: Known): AppError[] {
  const locale = i18n.locale || undefined;
  const clock = (at: string) => formatter(locale, { timeStyle: 'short' }).format(new Date(at));
  const day = (at: string) => dayAndTime(new Date(at), now, locale);
  /** "since yesterday, 10:25 PM": the near days are words, so inside a sentence they start small. */
  const since = (at: string) => {
    const said = day(at);
    const near = dayOf(now).getTime() - dayOf(new Date(at)).getTime() < 90_000_000;
    const when = near ? `${said.charAt(0).toLocaleLowerCase(locale)}${said.slice(1)}` : said;
    return i18n._(msg`since ${when}`);
  };
  const errors: AppError[] = [];

  /** Put off as it is now, and it has not worked since. */
  const isPutOff = (targets: [string, string][], worked?: string | null) =>
    targets.every(([target, basis]) => {
      const mark = marks?.get(target);
      if (!mark?.hides(basis, now)) return false;
      const at = mark.updated_date ?? mark.created_date;
      return !worked || !at || new Date(worked) <= new Date(at);
    });

  // A sign-in's row in Connections: which account it is, and whether the provider let it go.
  const signIns = connections.filter((row) => row.kind === ConnectionKind.OAuth);
  const rowOf = (provider: string, group: string, account: string) => {
    const rows = signIns.filter((row) => row.provider === provider && (!group || (row.group ?? '') === group));
    return rows.find((row) => account && [row.account_key, row.identity].includes(account)) ?? rows[0];
  };

  const broken = new Map<string, { source: DataSource; problem: Problem }[]>();
  const causeOf = new Map<string, string>();
  for (const source of sources) {
    const problem = problemOf(source, specFor(source.provider));
    if (!problem) continue;
    const { signIn } = problem;
    const row = signIn && rowOf(signIn.provider, signIn.group, signIn.account);
    const cause = signIn
      ? placeOf.signIn(signIn.provider, row?.group ?? signIn.group, row?.account_key ?? signIn.account)
      : (problem.cause ?? placeOf.source(source.id));
    broken.set(cause, [...(broken.get(cause) ?? []), { source, problem }]);
    causeOf.set(source.id, cause);
  }

  // What an automation's last run says went wrong: its source, when exactly one of that driver does not work.
  const failed = automations.flatMap((automation) => {
    const run = automation.last_run;
    if (run?.status !== 'failed') return [];
    const read = run.data_driver ? sources.filter((s) => s.provider === run.data_driver) : [];
    const stuck = read.filter((s) => causeOf.has(s.id));
    if (!stuck.length && read.length && read.every((s) => s.last_synced_at && time(s.last_synced_at) > time(run.ts)))
      return []; // what failed it works again
    return [{ automation, run, cause: stuck.length === 1 ? causeOf.get(stuck[0].id) : undefined }];
  });

  for (const row of signIns) {
    const cause = placeOf.signIn(row.provider, row.group, row.account_key);
    if (row.state === ConnectionState.NeedsReauth && !broken.has(cause)) broken.set(cause, []);
  }

  for (const [cause, stopped] of broken) {
    const first = stopped.length ? stopped[0] : undefined;
    const { source, problem } = { source: first?.source, problem: first?.problem };
    const signIn = problem?.signIn;
    const row = signIn
      ? rowOf(signIn.provider, signIn.group, signIn.account)
      : signIns.find((r) => placeOf.signIn(r.provider, r.group, r.account_key) === cause);
    const isSignIn = !!signIn || !problem;
    const signedOut = i18n._(msg`Signed out`);
    const name =
      source && stopped.length === 1
        ? nameOf(source)
        : isSignIn
          ? row?.display_name || signIn?.title || row?.provider || ''
          : i18n._(msg`${stopped.length} sources of ${source?.provider ?? ''}`);
    const places: Record<Place, string> = isSignIn ? { [cause]: signedOut } : {};
    const waiting: AppError['waiting'] = [];
    const answers: NonNullable<AppError['dismiss']>['answers'] = [];
    const worked = latest(stopped.map((s) => s.source.last_synced_at));
    /** One more answer it did not take: it matters again. */
    const pressed = latest(stopped.flatMap((s) => (s.source.held_answers ?? []).map((held) => held.at)));
    for (const one of stopped) {
      places[placeOf.source(one.source.id)] = one.problem.chip;
      if (isSignIn || stopped.length > 1)
        waiting.push({
          kind: 'source',
          id: one.source.id,
          source: one.source,
          name: nameOf(one.source),
          note: one.source.last_synced_at ? i18n._(msg`nothing new since then`) : i18n._(msg`nothing read yet`),
        });
    }
    for (const one of stopped)
      for (const held of one.source.held_answers ?? []) {
        const yes = answered(held);
        const title = held.title || i18n._(msg`Untitled event`);
        places[heldAt(one.source, held)] = i18n._(msg`${yes} not sent`);
        answers.push({ source: one.source, item: held.item_id });
        waiting.push({
          kind: 'answer',
          id: held.item_id,
          name: i18n._(msg`Your ${yes} to ${title}`),
          note: held.sends_itself ? i18n._(msg`sent when fixed`) : i18n._(msg`not sent`),
        });
      }
    for (const { automation, run, cause: its } of failed) {
      if (its !== cause) continue;
      places[placeOf.automation(automation.id)] = i18n._(msg`Failed`);
      const at = clock(run.ts);
      waiting.push({
        kind: 'automation',
        id: automation.id,
        name: automation.name,
        note: i18n._(msg`failed at ${at}`),
      });
    }

    const targets: [string, string][] = isSignIn
      ? [
          [
            [
              `${User.type}-${userId}/error`,
              row?.provider ?? signIn?.provider,
              row?.group ?? signIn?.group,
              row?.account_key,
            ]
              .filter(Boolean)
              .join('/'),
            problem?.basis ?? 'signed_out',
          ],
        ]
      : stopped.map((s) => [`${placeOf.source(s.source.id)}/error`, s.problem.basis]);
    const count = waiting.length;
    const from = worked ?? (source?.created_date ? new Date(source.created_date).toISOString() : undefined);
    const detail = source ? source.error_detail || source.setup_needs?.[0]?.detail || source.setup_detail : row?.detail;
    const last = source?.last_attempted_at ? time(source.last_attempted_at) : undefined;
    const fixes = problem?.fixes ?? [
      {
        label: i18n._(msg`Reconnect`),
        waits: i18n._(msg`Waiting for ${row?.display_name || name}…`),
        run: {
          kind: 'sign-in' as const,
          provider: row?.provider ?? '',
          group: row?.group,
          account: row?.account_key,
          scopes: row?.scopes,
        },
      },
    ];
    errors.push({
      key: cause,
      tone: problem?.tone ?? 'red',
      places,
      name,
      line: [
        problem?.line ?? problem?.chip ?? signedOut,
        isSignIn && count > 1 ? i18n._(msg`${count} things waiting`) : '',
      ]
        .filter(Boolean)
        .join(' · '),
      title: problem ? problem.title(name) : i18n._(msg`${name} is signed out`),
      why: isSignIn ? undefined : problem?.why,
      account: isSignIn ? row?.identity || undefined : undefined,
      // One never set up did not break at any time.
      since: from && problem?.tone !== 'yellow' ? since(from) : undefined,
      waiting,
      browser: problem?.browser ? source : undefined,
      fixes,
      dismiss: marks ? { marks: targets, answers } : undefined,
      dismissed: isPutOff(targets, latest([worked, pressed])),
      listed: true,
      details: {
        id: cause,
        level: 'error',
        title: name,
        message: detail || undefined,
        detail: {
          response: { message: detail || undefined },
          firstAt: (source?.consecutive_failures ?? 0) > 1 ? undefined : last,
          lastAt: last,
          count: source?.consecutive_failures,
        },
        timestamp: last ?? now.getTime(),
      },
    });
  }

  // An answer its calendar refused by itself, or could not take while it works otherwise.
  for (const source of sources) {
    if (causeOf.has(source.id)) continue;
    for (const held of source.held_answers ?? []) {
      if (isOnItsWay(source, held)) continue;
      const yes = answered(held);
      const title = held.title || i18n._(msg`Untitled event`);
      const calendar = nameOf(source);
      const place = heldAt(source, held);
      errors.push({
        key: place,
        tone: 'red',
        places: { [place]: i18n._(msg`${yes} not sent`) },
        name: title,
        line: i18n._(msg`${yes} not sent`),
        title: i18n._(msg`Your ${yes} to ${title} was not sent`),
        why: held.sends_itself
          ? i18n._(msg`${calendar} did not answer. It is sent at its next read.`)
          : i18n._(msg`${calendar} did not take it`),
        since: since(held.at),
        waiting: [],
        fixes: [{ label: i18n._(msg`Try again`), run: { kind: 'answer', source, held } }],
        dismiss: { answers: [{ source, item: held.item_id }] },
        dismissed: false,
        listed: true,
        details: {
          id: place,
          level: 'error',
          title,
          message: held.detail,
          detail: { response: { message: held.detail }, lastAt: time(held.at) },
          timestamp: time(held.at),
        },
      });
    }
  }

  for (const automation of automations) {
    const own = failed.find((f) => f.automation === automation);
    const problem = automation.then.find((part) => part.problem)?.problem;
    if (own?.cause || (!own && !problem)) continue;
    const { id, name } = automation;
    const text = own ? own.run.error || i18n._(msg`Its last run failed`) : problem!;
    const at = own ? clock(own.run.ts) : '';
    const target: [string, string] = [`${placeOf.automation(id)}/error`, signature(text)];
    const live = automation.enabled && (!automation.status || automation.status === 'active');
    errors.push({
      key: placeOf.automation(id),
      tone: own ? 'red' : 'yellow',
      places: { [placeOf.automation(id)]: own ? i18n._(msg`Failed`) : i18n._(msg`Cannot run`) },
      name,
      line: own ? i18n._(msg`Failed at ${at}`) : i18n._(msg`Cannot run`),
      title: own ? i18n._(msg`${name} failed`) : i18n._(msg`${name} cannot run`),
      why: own ? `${day(own.run.ts)} · ${text}` : text,
      waiting: [],
      fixes: own
        ? [{ label: i18n._(msg`Run again`), run: { kind: 'automation', automation } }, diagnose()]
        : [{ label: i18n._(msg`Open`), run: { kind: 'automation', automation, open: true } }, diagnose()],
      dismiss: marks ? { marks: [target] } : undefined,
      dismissed: isPutOff([target], automation.last_ok),
      listed: live && automation.group !== 'builtin',
      details: {
        id: placeOf.automation(id),
        level: 'error',
        title: name,
        message: text,
        detail: { response: { message: text }, lastAt: own && time(own.run.ts) },
        timestamp: own ? time(own.run.ts) : now.getTime(),
      },
    });
  }

  for (const alert of alerts) {
    // The same failure, said by the button that met it: its source or automation says it already.
    if (alert.typeId && errors.some((e) => alert.typeId! in e.places)) continue;
    errors.push({
      key: alert.id,
      tone: alert.level === 'error' ? 'red' : 'yellow',
      places: {},
      name: alert.title,
      line: [alert.message, (alert.count ?? 1) > 1 ? `×${alert.count}` : ''].filter(Boolean).join(' · '),
      title: alert.title,
      why: alert.message,
      waiting: [],
      fixes: [
        ...(alert.actions ?? []).map(
          (action, i): Fix => ({ label: action.label, run: { kind: 'alert', alert, action: i } }),
        ),
        diagnose(),
      ],
      dismiss: { alert: alert.id },
      dismissed: false,
      listed: true,
      details: alert,
    });
  }

  for (const warning of warnings) if (!isInformational(warning)) errors.push(errorOfWarning(warning, now));
  return errors.sort((a, b) => Number(a.tone === 'yellow') - Number(b.tone === 'yellow'));
}

/** The button of a condition of the app itself, in one word; it does what pressing the condition always did. */
const WARNING_FIX: Record<string, () => string> = {
  [WARNING_IDS.CLOUD_DISCONNECTED]: () => i18n._(msg`Sign in`),
  [WARNING_IDS.CLOUD_CONNECTION_LOST]: () => i18n._(msg`Reconnect`),
  [WARNING_IDS.CLOUD_CONNECTION_AUTH_REJECTED]: () => i18n._(msg`Reconnect`),
  [WARNING_IDS.NO_HARNESS]: () => i18n._(msg`Set up`),
  [WARNING_IDS.HARNESS_LOGIN]: () => i18n._(msg`Sign in`),
  [WARNING_IDS.SNIFFER_ACTIVE]: () => i18n._(msg`Turn off`),
  [WARNING_IDS.HUB_REQUEST_FAILED]: () => '',
};

export function errorOfWarning(warning: UserWarning, now: Date): AppError {
  const label = warning.action?.label ?? WARNING_FIX[warning.id]?.() ?? i18n._(msg`Open`);
  return {
    key: warning.id,
    tone: warning.color === 'red' ? 'red' : 'yellow',
    places: {},
    name: warning.message,
    line: warning.description ?? '',
    title: warning.message,
    why: warning.description,
    waiting: [],
    fixes: [
      ...(label ? [{ label, run: { kind: 'warning' as const, warning } }] : []),
      ...(isInformational(warning) ? [] : [diagnose()]),
    ],
    dismiss: { warning },
    dismissed: false,
    listed: true,
    details: {
      id: warning.id,
      level: 'warning',
      title: warning.message,
      message: warning.description,
      timestamp: now.getTime(),
    },
  };
}
