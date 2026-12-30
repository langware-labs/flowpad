/**
 * Runs a locked app where jsdom does not: it loads no `srcdoc` and runs no module script. What runs is what the
 * host wrote into the frame (`lockedDocument`): the same runtime, then the app's own scripts, in the frame's window.
 */
import { act, waitFor } from '@testing-library/react';
import { expect } from 'vitest';

const parse = (html: string | null | undefined) => new DOMParser().parseFromString(html ?? '', 'text/html');

/** A module script as a function body: its import of the SDK is the only one an app may have. */
const asFunction = (module: string) =>
  `(async () => {${module.replace(/import\s*{([^}]*)}\s*from\s*['"]\/sdk\/flowpad-sdk\.js['"];?/g, 'const {$1} = globalThis.flowpadSdk;')}\n})()`;

/** jsdom lays nothing out: what an app watches comes into view when the test says so (`bringIntoView`). */
type Report = (seen: { target: Element; intersectionRatio: number }[]) => void;
const watching = new WeakMap<Document, { report: Report; watched: Set<Element> }>();

export function bringIntoView(page: Document, ratio = 1): void {
  const { report, watched } = watching.get(page)!;
  report([...watched].map((target) => ({ target, intersectionRatio: ratio })));
}

export function runLockedApp(frame: HTMLIFrameElement): Document {
  const outer = parse(frame.getAttribute('srcdoc'));
  const app = parse(outer.querySelector('iframe')?.getAttribute('srcdoc'));
  const realm = frame.contentWindow as Window & typeof globalThis & { eval: (code: string) => unknown };
  const parent = {
    postMessage: (data: unknown) =>
      act(() => {
        const said = { data: structuredClone(data), source: frame.contentWindow };
        window.dispatchEvent(new MessageEvent('message', said));
      }),
  };
  Object.defineProperty(realm, 'parent', { value: parent, configurable: true });
  realm.ResizeObserver = class { observe() {} unobserve() {} disconnect() {} };
  const watched = new Set<Element>();
  Object.defineProperty(realm, 'IntersectionObserver', {
    configurable: true,
    value: class {
      constructor(report: Report) {
        watching.set(realm.document, { report, watched });
      }
      observe = (element: Element) => void watched.add(element);
      disconnect = () => watched.clear();
    },
  });
  const scripts = [...app.querySelectorAll('script')].filter((s) => s.type !== 'importmap');
  scripts.forEach((s) => s.remove());
  realm.document.body.innerHTML = app.body.innerHTML;
  const failed = (error: unknown) => void realm.dispatchEvent(new realm.ErrorEvent('error', { error }));
  for (const { type, textContent } of scripts) {
    try {
      const ran = realm.eval(type === 'module' ? asFunction(textContent ?? '') : (textContent ?? ''));
      if (type === 'module') void (ran as Promise<void>).catch(failed);
    } catch (error) {
      failed(error);
    }
  }
  return realm.document;
}

/** The frame with this test id, once the host has drawn it, with its app running. */
export async function runAppIn(testId: string): Promise<Document> {
  const frame = await waitFor(() => {
    const found = document.querySelector<HTMLIFrameElement>(`iframe[data-testid="${testId}"]`);
    expect(found, testId).not.toBeNull();
    return found!;
  });
  return runLockedApp(frame);
}
