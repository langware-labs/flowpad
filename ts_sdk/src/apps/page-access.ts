/**
 * A page Flowpad did not open (a dev server's) asks the user for permission to use it.
 *
 * It holds no state key, so the local server refuses its calls (`page-key.ts`). The first refusal asks, once per
 * load: a message arrives in Flowpad, and the page's notice says where it stands, with a button that asks again.
 * Approved, the page opens its own address again, as it was, with the key it was given. Who may ask, and how often,
 * is the server's to say (`flow_sdk/core/webapp/page_access.py`).
 */
import { backendOrigin } from '../config';
import { TypeId } from '../models/TypeId';
import { reopenWith, stateKey, type Refusal } from './page-key';
import { askingAnswered, MESSAGES, showNotice, showPageStateError } from './page-notice';

/** The kind of a page's request, on its message in App access. */
export const PAGE_ACCESS_KIND = 'page.access_request';

/** A page's request as Flowpad has it (`flow_sdk/schema/data_spec/page_state_spec.py`). */
export interface PageAccessRequest {
  id: string;
  origin: string;
  path: string;
  /** The app that answers there, by its title. Empty for a page that is no app's. */
  app: string;
  /** The folder its server runs from, when a yes goes to that and not to an app. */
  folder: string;
  /** How long a yes lasts: until Flowpad restarts, until its one file changes, or until it is taken back. */
  lasts: 'restart' | 'change' | 'removed';
  /** `ended`: it was let in, and another program answers there now. */
  status: 'open' | 'approved' | 'rejected' | 'expired' | 'removed' | 'ended';
  asked_at: string | null;
  /** How many times the page asked. */
  times: number;
  /** When an open request stops waiting for an answer. */
  closes_at: string | null;
}

/** What a file a link names is answered with: a key, or what the person is asked. */
export interface OpenedPage extends Pick<PageAccessRequest, 'app' | 'lasts'> {
  key: string | null;
}

interface Answer {
  status: 'allowed' | 'waiting' | 'approved' | 'declined' | 'blocked' | 'busy' | 'expired' | 'unknown';
  ticket: string | null;
  key: string | null;
}

const SAYS: Partial<Record<Answer['status'] | 'failed', string>> = {
  waiting: 'This page asked to use Flowpad. Approve it in Flowpad to continue.',
  declined: 'This page may not use Flowpad: the request was declined.',
  blocked: 'This page may not use Flowpad: its requests were declined. It can ask again after Flowpad restarts.',
  busy: 'Too many pages wait for an answer in Flowpad. Answer them there, then request again.',
  expired: "Nobody answered this page's request to use Flowpad.",
  failed: "Flowpad could not take this page's request to use it.",
};
const CHECK_EVERY_MS = 1500;

/** This load asked and was answered; nothing asks again but the button. */
let asked = false;
/** What the page shows for the request it waits on; null while it waits on none. */
let ticket: string | null = null;

/**
 * Ask for permission, once per load: a call was refused (`refused`), or got no answer. Until Flowpad answered the page
 * says nothing: one that was let in before is in again at once. A page that may not ask says why it was refused.
 */
export async function askForAccess(refused?: Refusal | null, again = false): Promise<void> {
  const why = () => refused && showPageStateError(refused);
  if (!mayAsk()) return void why();
  if (asked && !again) return;
  asked = true; // before anything is awaited: a page's first calls are refused together
  try {
    const answer = await call('ask', { path: location.pathname.slice(0, 200), again });
    if (answer.status === 'allowed') {
      asked = false; // this page has a key: the call that failed did so for another reason
      return;
    }
    if (answer.status === 'approved' && answer.key) return reopenWith(answer.key); // let in before
    askingAnswered(true);
    const waits = ticket !== null;
    ticket = answer.ticket;
    say(answer.status);
    if (ticket && !waits) void waitForAnswer();
  } catch (error) {
    const status = refusedWith(error);
    if (!status) {
      asked = false; // Flowpad is not running: the next call that fails asks
      if (again) askingAnswered(false);
    } else if (status === 403) why(); // a page that may never ask
    else say('failed');
  }
}

const REQUEST_AGAIN = { label: 'Request again', run: () => void askForAccess(undefined, true) };

function say(status: keyof typeof SAYS): void {
  showNotice(SAYS[status] ?? '', status === 'blocked' ? undefined : REQUEST_AGAIN);
}

async function waitForAnswer(): Promise<void> {
  let running = true;
  while (ticket) {
    await new Promise((resolve) => setTimeout(resolve, CHECK_EVERY_MS));
    let answer: Answer;
    try {
      answer = await call('wait', { ticket });
    } catch (error) {
      const status = refusedWith(error);
      if (status && status < 500) return void (ticket = null); // it takes no more requests from this page
      if (running) askingAnswered(false); // not running (a dev server says 5xx for it): say so once, keep looking
      running = false;
      continue;
    }
    askingAnswered(true);
    running = true;
    if (answer.status === 'waiting') continue;
    ticket = null;
    if (answer.status === 'approved' && answer.key) reopenWith(answer.key);
    else if (answer.status === 'unknown') {
      asked = false; // Flowpad restarted and knows nothing of the request
      void askForAccess();
    } else say(answer.status);
  }
}

/** The status Flowpad refused a call with; undefined when it gave no answer. */
function refusedWith(error: unknown): number | undefined {
  return (error as { response?: { status?: number } }).response?.status;
}

/** A page on the web protocol whose Flowpad is another origin on this computer. */
function mayAsk(): boolean {
  if (typeof document === 'undefined' || !location.protocol.startsWith('http')) return false;
  const flowpad = backendOrigin(); // not where the calls go: a dev server's page calls its own origin, which passes them on
  return !!flowpad && flowpad !== location.origin && ['localhost', '127.0.0.1'].includes(new URL(flowpad).hostname);
}

async function call(what: 'ask' | 'wait', body: object): Promise<Answer> {
  const { apiClient } = await import('../client');
  return (await apiClient.post(`/api/v1/page-access/${what}`, body)) as Answer;
}

/** What Flowpad's own window does about the pages that ask: the server answers these to no page. */
export const pageAccess = {
  /** Every page that asked since Flowpad started and everything let in before; null where this window may not answer. */
  async list(): Promise<PageAccessRequest[] | null> {
    const { apiClient } = await import('../client');
    return (apiClient.get('/api/v1/page-access') as Promise<PageAccessRequest[]>).catch((error) => {
      if (refusedWith(error) === 403) return null;
      throw error;
    });
  },
  async decide(id: string, decision: 'approve' | 'reject' | 'remove'): Promise<PageAccessRequest> {
    const { apiClient } = await import('../client');
    return (await apiClient.post(`/api/v1/page-access/${id}`, { decision })) as PageAccessRequest;
  },
  /** The key the `.html` file at `path` runs with, now that the person allows it (`allow`) or because they did before;
   *  null: ask them. `app` is then the name of the app whose folder it is in, '' for a page of its own, and `lasts` how
   *  long an Always does. */
  async open(path: string, allow?: 'once' | 'always'): Promise<OpenedPage> {
    const { apiClient } = await import('../client');
    return (await apiClient.post('/api/v1/page-access/open', { path, allow })) as OpenedPage;
  },
};

export interface HtmlPage {
  /** What the page was opened about: named typed ids, e.g. `{ process: 'agentic_process-<id>' }`. */
  context: Record<string, string>;
  /** The session the page was opened beside, when its opener named one. */
  process: TypeId | null;
  /** False on a server that does not demand keys (the hub, a dev run): the page then has no context. */
  enforced: boolean;
}

/**
 * The one call an HTML page makes to learn what it was opened about. Reads the state its key stands for;
 * with a missing or unknown key it rejects, and the page asks for permission or says inside itself why.
 */
export async function htmlPage(): Promise<HtmlPage> {
  const { apiClient } = await import('../client');
  const data = (await apiClient.get('/api/v1/page-state')) as {
    enforced: boolean;
    state: { context?: Record<string, string> } | null;
  };
  if (data.enforced && !data.state) {
    const reason = stateKey() ? 'unknown' : 'missing';
    void askForAccess(reason);
    throw new Error(MESSAGES[reason]);
  }
  const context = data.state?.context ?? {};
  return {
    context,
    process: context.process ? new TypeId(context.process) : null,
    enforced: data.enforced,
  };
}
