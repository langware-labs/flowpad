const files = import.meta.glob<string>(
  '../../../../flow_sdk/system_projects/flowpad_assistant/agentic-assets/webapp/conversation-*/index.html',
  { query: '?raw', import: 'default' },
);

/** The apps Flowpad ships, by the name of their folder: each answers its file, bundled with the UI so the desktop and
 *  the hub show the same one. */
export const SHIPPED_APPS: Record<string, () => Promise<string>> = Object.fromEntries(
  Object.entries(files).map(([path, load]) => [path.split('/').at(-2)!, load]),
);

/** The app of a conversation the hub itself writes, by the kind the hub stamps on it. */
export const APP_OF_KIND: Record<string, string> = { monitoring: 'conversation-monitoring', it: 'conversation-it' };

/** The app of a request for help. A request is a message, so it can be in any conversation: with a person, at a desk. */
export const HELP_REQUEST_APP = 'conversation-diagnosis';
