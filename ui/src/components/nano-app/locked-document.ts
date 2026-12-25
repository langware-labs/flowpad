import guest from 'virtual:nano-guest';
import pageCss from '@src/styles/app-page.css?raw';

/**
 * What a locked app may load: its own inline script and styles, and images it carries. Nothing from a network, by
 * any road — no request, image, font, form, frame or peer connection (`docs/snippets/conversation-apps.md`).
 */
const POLICY = [
  "default-src 'none'",
  "script-src 'unsafe-inline' data:",
  "style-src 'unsafe-inline'",
  'img-src data: blob:',
  'font-src data:',
  'media-src data: blob:',
  "connect-src 'none'",
  "frame-src 'none'",
  "form-action 'none'",
  "base-uri 'none'",
  "require-trusted-types-for 'script'",
  'trusted-types default',
].join('; ');

/** The same import an app of this computer writes answers the guest: one file, both ways of showing it. */
const SDK_MODULE = `data:text/javascript,${encodeURIComponent(
  'const sdk = globalThis.flowpadSdk; export const nano = sdk.nano, conversationApp = sdk.conversationApp;',
)}`;
const RUNTIME =
  `<style>${pageCss}</style><script type="importmap">${JSON.stringify({ imports: { '/sdk/flowpad-sdk.js': SDK_MODULE } })}</script>` +
  // `</script` inside a string of the bundle must not close the tag it is written into.
  `<script>${guest.replace(/<\/script/gi, '<\\/script')}</script>`;

const attribute = (text: string) => text.replace(/&/g, '&amp;').replace(/"/g, '&quot;');

/** `html` with no frame of its own (`guest.ts` says why), and with the look and the guest runtime first in its
 *  head: before any script of the app, and under its styles. */
function withRuntime(app: string): string {
  const html = app.replace(/<(\/?)i?frame\b/gi, '<$1no-frame');
  const head = /<head[^>]*>/i.exec(html);
  const at = head ? head.index + head[0].length : (/<!doctype[^>]*>/i.exec(html)?.[0].length ?? 0);
  return html.slice(0, at) + RUNTIME + html.slice(at);
}

/**
 * The document a locked app is shown in: an outer page that holds the policy and one inner frame that holds the
 * app. Two, because a page's own policy does not stop it from navigating ITSELF away, and its parent's does. The
 * outer page only passes messages on. Both are `srcdoc`, so no server serves them and the hub shows the same.
 */
export function lockedDocument(html: string): string {
  return `<!doctype html><html><head><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" content="${POLICY}">
<style>html,body{margin:0;height:100%}iframe{display:block;width:100%;height:100%;border:0}</style></head><body>
<script>addEventListener('message',(e)=>{const app=frames[0];
if(e.source===parent)app?.postMessage(e.data,'*');else if(e.source===app)parent.postMessage(e.data,'*')})</script>
<iframe sandbox="allow-scripts" srcdoc="${attribute(withRuntime(html))}"></iframe></body></html>`;
}
