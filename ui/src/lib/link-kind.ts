/**
 * What a detected link IS — the classification every link surface shares. Pure: no
 * DOM, no navigation. Detection (`link-matches.ts`) finds a link in text; this says
 * which kind it is; `components/links/link-actions.ts` decides what can be done with it.
 */
import { isLightboxMedia } from '@src/components/ui/media-lightbox';

/**
 * - `web`    — an http(s) page on another origin.
 * - `app`    — an address inside this app (`/dock/…`, or this origin's URL of one).
 * - `entity` — a TypeId (`skill-<uuid>`).
 * - `file`   — a path or `file://` URL, resolved by the backend against the link's source.
 * - `command` — `! cmd`, a command the user is asked to run (`COMMAND_LINK`).
 */
export type LinkKind = 'web' | 'app' | 'entity' | 'file' | 'command';

/**
 * A command the user is asked to run in the agent's shell mode: `!`, optional spaces, then a
 * command — a word starting lowercase or a path (`! gcloud auth login`, `!./run.sh`). Prose that
 * merely starts with `!` (`! Important`) is not one.
 */
export const COMMAND_LINK = /^!\s*[a-z_./~$]/;

const APP_PATH = /^\/(dock|win|dev)\//;
const TYPE_ID = /^[a-z_]+-(?:@[\w.-]+|[0-9a-f]{8}-[0-9a-f-]{27})$/i;
/** A position suffix a file reference may carry: `a.png:3`, `a.png:3:7`, `a.png#L3`. */
const POSITION_SUFFIX = /(?::\d+(?::\d+)?|#L\d+)$/;

/** The position a file reference carries (`:3`, `:3:7`, `#L3`), or ''. */
export const positionOf = (link: string): string => POSITION_SUFFIX.exec(link)?.[0] ?? '';

export const isWebUrl = (link: string): boolean => /^https?:\/\//i.test(link);

/** A web address longer than this is shown by a label or its host, never whole. */
export const LONG_ADDRESS = 60;

/** The host of a web address (`example.org:8080`), or the text itself when it is not one. */
export function hostOf(url: string): string {
  try {
    return new URL(url).host || url;
  } catch {
    return url;
  }
}

/** A web address written without its scheme: `clau.de/reset`, `example.org`, `x.io:8080/a?b`. */
const BARE_HOST = /^(?:[a-z0-9-]+\.)+[a-z]{2,}(?::\d+)?(?<rest>[/?#]\S*)?$/i;

const LOCAL_HOST = /^(?:localhost|\d{1,3}(?:\.\d{1,3}){3}):\d+(?:[/?#]\S*)?$/i;

/**
 * The http URL of this machine, or a numbered one, written with its port and no scheme
 * (`localhost:5001/dock`, `127.0.0.1:8093`), or null. Unlike a dotted host, never a file path.
 */
export function localWebUrl(link: string): string | null {
  return LOCAL_HOST.test(link) ? `http://${link}` : null;
}

/**
 * The https URL a scheme-less web address names, or null when the link is not shaped like
 * one. `sure` means it carries a path after the host (`clau.de/reset`) — no relative file
 * path starts with a dotted host — while a bare `README.md` reads as a host too, so a
 * caller tries it as a file first.
 */
export function bareWebUrl(link: string): { url: string; sure: boolean } | null {
  const local = localWebUrl(link);
  if (local) return { url: local, sure: true };
  const match = BARE_HOST.exec(link);
  return match ? { url: `https://${link}`, sure: Boolean(match.groups?.rest) } : null;
}

/** The in-app address an app URL copied from this browser names, or null when it is not one. */
export function appLinkPath(link: string, origin: string): string | null {
  if (APP_PATH.test(link)) return link;
  link = localWebUrl(link) ?? link;
  if (!isWebUrl(link)) return null;
  try {
    const url = new URL(link);
    return url.origin === origin && APP_PATH.test(url.pathname) ? url.pathname + url.search : null;
  } catch {
    return null;
  }
}

export function linkKind(link: string, origin: string): LinkKind {
  if (COMMAND_LINK.test(link)) return 'command';
  if (appLinkPath(link, origin)) return 'app';
  if (isWebUrl(link) || localWebUrl(link)) return 'web';
  if (TYPE_ID.test(link)) return 'entity';
  return 'file';
}

/**
 * The file name to preview a link by, or null when it is not an image or video.
 * A web URL is judged by its path (not its query); a file reference, without its position.
 */
export function lightboxMediaName(link: string): string | null {
  let name = link;
  if (isWebUrl(link)) {
    try {
      name = new URL(link).pathname;
    } catch {
      return null;
    }
  } else {
    name = link.replace(POSITION_SUFFIX, '');
  }
  return isLightboxMedia(name) ? name.split(/[/\\]/).pop() || name : null;
}

/** The command a command link runs: its text without the `!` and the spaces after it. Any other link as is. */
export function commandOf(link: string): string {
  return COMMAND_LINK.test(link) ? link.replace(/^!\s*/, '').trim() : link;
}
