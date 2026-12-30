/** A button as data → nano-app → conversation app → what shows it (the screen, a message, a notification): each layer may
 *  import only what is under it. */
import { readdirSync, readFileSync } from 'node:fs';
import { join, resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const UI = resolve(__dirname, '../../src');
const APPS = resolve(__dirname, '../../../ts_sdk/src/apps');
/** What a file imports at run time: a type is gone by then. */
const imports = (path: string) =>
  [...readFileSync(path, 'utf8').matchAll(/^(?:import|export)\s+(?!type\b)[^;]*?from\s+'([^']+)'/gms)].map((m) => m[1]);
const folder = (name: string) => readdirSync(join(UI, 'components', name)).map((file) => join(UI, 'components', name, file));

describe('the layers of a conversation app', () => {
  it('what runs inside a locked frame reaches no SDK', () => {
    expect(imports(join(APPS, 'nano-protocol.ts'))).toEqual([]);
    expect(imports(join(APPS, 'nano-core.ts'))).toEqual(['./nano-protocol']);
    expect(imports(join(APPS, 'conversation-app.ts'))).toEqual([]);
    expect(imports(join(APPS, 'guest.ts')).sort()).toEqual(['../utils/duration', '../viewers/dom', './conversation-app', './nano-core', './nano-protocol']);
    for (const file of ['../viewers/dom.ts', '../utils/duration.ts']) expect(imports(join(APPS, file))).toEqual([]);
  });

  it('a button is data and its look: it knows no app and no screen', () => {
    expect(imports(join(APPS, '../models/ChannelSpec.ts'))).toEqual([]);
    for (const path of folder('action-buttons'))
      for (const from of imports(path)) expect(from, `${path} imports ${from}`).not.toMatch(/conversation|nano|apps\/|entities|^@sdk$/);
  });

  it('the frame of a nano-app knows no message and no conversation', () => {
    for (const path of folder('nano-app'))
      for (const from of imports(path)) expect(from, `${path} imports ${from}`).not.toMatch(/conversation|entities|^@sdk$/);
  });

  it('a conversation app knows no screen that shows it, and only one file names the shipped ones', () => {
    for (const path of folder('conversation-app')) {
      for (const from of imports(path)) expect(from, `${path} imports ${from}`).not.toMatch(/components\/conversation\//);
      if (!path.endsWith('shipped.ts')) expect(readFileSync(path, 'utf8'), path).not.toMatch(/agentic-assets|['"`]conversation-(app-access|actions|automations|diagnosis|it|monitoring)['"`]/);
    }
  });

  it('what every app is handed names no app: what a message is about is a value and its kind', () => {
    const shared = [join(APPS, 'conversation-app.ts'), ...['feed.ts', 'actions.ts', 'shown.ts', 'active-app.ts', 'useConversationApp.tsx', 'useRunningApp.tsx'].map((name) => join(UI, 'components/conversation-app', name))];
    for (const path of shared) expect(readFileSync(path, 'utf8'), path).not.toMatch(/\bit[._]re(ply|quest)|issue|page[._]access/i);
  });

  it('a notification draws what is registered for it, and imports no app and no conversation', () => {
    for (const file of readdirSync(join(UI, 'notifications')).filter((name) => /\.tsx?$/.test(name)))
      for (const from of imports(join(UI, 'notifications', file))) expect(from, `${file} imports ${from}`).not.toMatch(/components\/(conversation|nano-app|action-buttons)/);
  });
});
