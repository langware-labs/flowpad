/**
 * Command links (`! cmd`) on every chat interface — xterm, UI chat, Vibe — in every mode and
 * every browser choice. See command_links_all_modes.md.
 *
 * Real app, real backend, real Claude Code: each surface shows one session whose transcript
 * already "said" the commands, running in a real terminal. Clicking "Run in chat" types `! cmd`
 * into that real Claude Code, whose shell mode runs it (Claude may answer, as when the user
 * types it); the command is a script that writes down its `BROWSER`, so every assertion reads
 * what really ran. Only the
 * external terminal is intercepted (it would open a window on the tester's screen), and the
 * browser profile list is routed (it would depend on the tester's own browsers).
 */
import { expect, test, type Browser, type BrowserContext, type Page, type Locator } from '@playwright/test';
import { randomUUID } from 'node:crypto';
import { chmod, mkdir, mkdtemp, readFile, readdir, realpath, rename, rm, writeFile } from 'node:fs/promises';
import { homedir, tmpdir } from 'node:os';
import { dirname, join, resolve } from 'node:path';
import { apiBase, apiContext } from '../_shared/api';
import { navigateInApp } from '../_shared/navigation';
import { forgetNewChatMode } from '../_shared/view-mode';
import { printedLinkPoint, sdkModule } from '../_shared/xterm';
import { openVibe } from '../vibe/_helpers';

const API = apiBase();
const PROFILE = { browser: 'chrome', profile: 'Profile 7' };

let root: string;
let projectId: string;
const seeded: string[] = [];
const seededDirs = new Set<string>();
/** Each seeded process's transcript file. */
const transcripts = new Map<string, string>();

/** The command each form carries: a script that records which form ran, and its BROWSER. */
// Relative: every mode runs in the session folder, and a short line is not word-wrapped by Claude Code.
const cmd = (tag: string) => `! sh mark.sh ${tag}`;

const FORMS = ['line', 'quoted', 'inline'] as const;
type Form = (typeof FORMS)[number];

const turn = () =>
  [
    'Run this in the prompt:',
    '',
    cmd('line'),
    '',
    // Each form on a row of its own: a long sentence is word-wrapped at the terminal's width, and a command split
    // over two rows is two half-commands to the link layer.
    'Then the recap:',
    '',
    `You run "${cmd('quoted')}" in the prompt,`,
    '',
    `or \`${cmd('inline')}\`, and tell me.`,
    '',
    'Not a command: ! Important note.',
  ].join('\n');

/** What `mark.sh <tag>` wrote: one entry per run, its BROWSER as content. */
async function runs(tag: string): Promise<string[]> {
  const files = await readdir(join(root, 'out')).catch(() => [] as string[]);
  return Promise.all(
    files
      .filter((f) => f.startsWith(`${tag}-`))
      .sort()
      .map((f) => readFile(join(root, 'out', f), 'utf8')),
  );
}

async function expectRan(tag: string, before: number, browser: RegExp | '' = ''): Promise<void> {
  await expect.poll(async () => (await runs(tag)).length, { message: `${tag} ran` }).toBeGreaterThan(before);
  const last = (await runs(tag)).at(-1)!;
  if (browser === '') expect(last).toBe('');
  else expect(last).toMatch(browser);
}

function claudeHomeDir(): string {
  return resolve(process.env.FLOWPAD_CLAUDE_HOME || process.env.CLAUDE_CONFIG_DIR || join(homedir(), '.claude'));
}

function claudeJsonPath(): string {
  const home = claudeHomeDir();
  return home === resolve(homedir(), '.claude') ? join(homedir(), '.claude.json') : join(home, '.claude.json');
}

/** Pre-trust (or clean up) this test's own temp workdir so Claude Code resumes straight to the session instead of its folder-trust prompt. */
async function setWorkdirTrust(folder: string, trusted: boolean): Promise<void> {
  const file = claudeJsonPath();
  await mkdir(dirname(file), { recursive: true });
  const raw = await readFile(file, 'utf8').catch(() => '{}');
  const data = (JSON.parse(raw) || {}) as { projects?: Record<string, Record<string, unknown>> };
  const projects = { ...(data.projects ?? {}) };
  if (trusted) {
    projects[folder] = { ...(projects[folder] ?? {}), hasTrustDialogAccepted: true };
  } else {
    delete projects[folder];
  }
  const tmp = `${file}.${process.pid}.${randomUUID()}.tmp`;
  await writeFile(tmp, JSON.stringify({ ...data, projects }, null, 2));
  await rename(tmp, file);
}

/** A stopped Claude session whose transcript holds the turn; it resumes in a real terminal. */
async function seedSession(): Promise<string> {
  const sessionId = randomUUID();
  const dir = join(claudeHomeDir(), 'projects', root.replace(/[^A-Za-z0-9]/g, '-'));
  await mkdir(dir, { recursive: true });
  seededDirs.add(dir);
  const base = {
    isSidechain: false,
    userType: 'external',
    entrypoint: 'cli',
    cwd: root,
    sessionId,
    version: '2.1.119',
  };
  const user = {
    ...base,
    parentUuid: null,
    uuid: randomUUID(),
    type: 'user',
    timestamp: new Date(Date.now() - 2000).toISOString(),
    message: { role: 'user', content: 'What should I run?' },
  };
  const assistant = {
    ...base,
    parentUuid: user.uuid,
    uuid: randomUUID(),
    type: 'assistant',
    timestamp: new Date(Date.now() - 1000).toISOString(),
    message: {
      id: `msg_${sessionId}`,
      type: 'message',
      role: 'assistant',
      model: 'claude-opus-5-5',
      content: [{ type: 'text', text: turn() }],
      stop_reason: 'end_turn',
      usage: { input_tokens: 1, output_tokens: 1 },
    },
  };
  const transcript = join(dir, `${sessionId}.jsonl`);
  await writeFile(transcript, `${JSON.stringify(user)}\n${JSON.stringify(assistant)}\n`);
  const rq = await apiContext();
  const proc = await (
    await rq.post(`${API}/api/v1/graph/agentic_process`, {
      data: {
        name: 'command links',
        project_id: projectId,
        workdir: root,
        worker_type: 'claude_code',
        session_id: sessionId,
        status: 'closed',
        visible: true,
        pty_mode: true,
        process_type: 'chat',
      },
    })
  ).json();
  await rq.dispose();
  seeded.push(proc.data.id);
  transcripts.set(proc.data.id, transcript);
  return proc.data.id;
}

const transcriptRows = async (processId: string) =>
  (await readFile(transcripts.get(processId)!, 'utf8'))
    .trim()
    .split('\n')
    .map((line) => JSON.parse(line) as { type: string; timestamp?: string; message?: { content?: unknown } });

/**
 * Commands Claude Code ran in its shell mode (each is a `<bash-input>` user entry), typed at or
 * after `since`. Claude appends a run's rows a moment after the command itself has run, so a count
 * taken right after an earlier test's run may not hold it yet; the row's own time says when it ran.
 */
async function shellInputs(processId: string, since: string): Promise<number> {
  return (await transcriptRows(processId)).filter(
    (row) =>
      row.type === 'user' && String(row.message?.content).startsWith('<bash-input>') && (row.timestamp ?? '') >= since,
  ).length;
}

// ── The surfaces ──────────────────────────────────────────────────────────────

interface Surface {
  name: string;
  /**
   * The session runs a command in its own shell mode. A terminal view keeps Claude Code
   * interactive; the chat and Vibe views switch it to print mode, which has none — there
   * "Run in chat" is not offered and a click falls back to a Flowpad terminal.
   */
  here: boolean;
  open: (page: Page, processId: string) => Promise<void>;
  /** Forms this surface shows as links. */
  forms: readonly Form[];
  click: (page: Page, form: Form) => Promise<void>;
  rightClick: (page: Page, form: Form) => Promise<void>;
}

const assistantTurn = (page: Page) =>
  page.locator('[data-testid="execution-message"][data-role="assistant"]:visible').last();
const domLink = (page: Page, form: Form): Locator =>
  assistantTurn(page)
    .locator(`[data-link="${cmd(form)}"]`)
    .first();

function domSurface(name: string, open: Surface['open']): Surface {
  return {
    name,
    here: false,
    open,
    forms: FORMS,
    click: (page, form) => domLink(page, form).click(),
    rightClick: (page, form) => domLink(page, form).click({ button: 'right' }),
  };
}

type Point = { x: number; y: number };

/** `act` on a form's command in the xterm — on its newest row, which may be Claude Code's echo of a run (`!  sh …`). */
const atXtermPoint = async (page: Page, form: Form, act: (point: Point) => Promise<void>) => {
  // Claude Code answers every `!` command, repainting the screen as it streams; a point read while
  // the rows still move is a different row by the time the mouse lands. Read it from a still screen,
  // the way a person clicks what they see.
  const screen = page.locator('.xterm-rows:visible').first();
  const still = async () => {
    let last = '';
    await expect
      .poll(
        async () => {
          const now = await screen.innerText();
          // The reply turn's spinner and timer repaint every second for as long as the model takes.
          // Its answer is not under test: stop it, so the screen can settle.
          if (now.includes('esc to interrupt'))
            await page.locator('.xterm:visible .xterm-helper-textarea').first().press('Escape');
          const same = now === last;
          last = now;
          return same;
        },
        { intervals: [1_000] },
      )
      .toBe(true);
  };
  // Not on Claude Code's prompt line: after a `!` command it suggests the next one there (`❯ ! sh …`).
  const pattern = new RegExp(`(?<!❯[\\s\\u00a0]*)!\\s+sh mark\\.sh ${form}`);
  await still();
  // An earlier form can have left the screen. Never scroll for it: in its fullscreen renderer
  // Claude Code owns the wheel (there is no xterm scrollback) and its scrolled view paints a
  // "Jump to bottom" pill over the rows. Give the terminal more rows instead: Claude Code repaints
  // its view at the new size, earlier turns included.
  // The grown size is this one action's: the page is shared by the serial tests, so it goes back once the mouse
  // has acted, even on a throw. Not before: the point is a spot on the grown screen. The repaint the restore
  // sets off needs no wait here, since every call starts from a still screen.
  const viewport = page.viewportSize();
  try {
    const forForm = page.locator('.xterm-rows:visible > div').filter({ hasText: pattern });
    for (let grow = 0; (await forForm.count()) === 0 && grow < 3; grow++) {
      const size = page.viewportSize() ?? { width: 1280, height: 720 };
      await page.setViewportSize({ width: size.width, height: size.height * 2 });
      await still();
    }
    await act(await printedLinkPoint(page, pattern));
  } finally {
    const now = page.viewportSize();
    if (viewport && now?.height !== viewport.height) await page.setViewportSize(viewport);
  }
};

const SURFACES: Surface[] = [
  {
    name: 'xterm',
    here: true,
    forms: FORMS,
    open: async (page, processId) => {
      await navigateInApp(page, `/dock/shell/agentic_process-${processId}?viewMode=advanced`);
      // The session is on screen: its first command on the first visit, a later one once the reply
      // has scrolled it up (the commands themselves are found through scrollback).
      // Or only Claude Code's latest reply (⏺ / ●), once the replies have scrolled every command up.
      await expect(page.locator('.xterm-rows:visible').first()).toContainText(
        /! +sh mark\.sh (line|quoted|inline)|[⏺●]/,
      );
    },
    click: (page, form) =>
      atXtermPoint(page, form, async (point) => {
        await page.mouse.move(point.x, point.y);
        await page.mouse.click(point.x, point.y);
      }),
    rightClick: (page, form) =>
      atXtermPoint(page, form, (point) => page.mouse.click(point.x, point.y, { button: 'right' })),
  },
  domSurface('UI chat', async (page, processId) => {
    await navigateInApp(page, `/dock/shell/agentic_process-${processId}?viewMode=standard`);
    await expect(assistantTurn(page)).toContainText('mark.sh line');
  }),
  domSurface('Vibe', async (page, processId) => {
    if (page.url().startsWith('http')) {
      await navigateInApp(page, `/dock/vibe/agentic_process-${processId}`);
      await expect(page.getByTestId('workspace-display-tab')).toBeVisible();
    } else {
      await openVibe(page, processId);
    }
    // Vibe is a layout: a session run as a terminal shows its terminal. This surface is the chat,
    // so pick Chat (a no-op when it is lit already).
    await page.locator('[data-testid="session-surface-chat"]:visible').first().click();
    await expect(assistantTurn(page)).toContainText('mark.sh line');
  }),
];

// ── Setup ─────────────────────────────────────────────────────────────────────

test.beforeAll(async () => {
  root = await realpath(await mkdtemp(join(tmpdir(), 'flowpad-cmdlinks-')));
  await writeFile(
    join(root, 'mark.sh'),
    '#!/bin/sh\nd=$(dirname "$0")/out; mkdir -p "$d"; printf %s "$BROWSER" > "$d/$1-$(date +%s)-$$"\n',
  );
  await chmod(join(root, 'mark.sh'), 0o755);
  // Claude Code may answer a run, and its own Bash tool shares the shell that `!` runs in: once it
  // ran `cd out` to look at the files, and the next `! sh mark.sh` found no mark.sh. Its tools are
  // not under test, so the session folder denies them; `!` is the user's shell mode, not a tool.
  await mkdir(join(root, '.claude'), { recursive: true });
  await writeFile(
    join(root, '.claude', 'settings.json'),
    JSON.stringify({ permissions: { deny: ['Bash', 'Edit', 'Write', 'NotebookEdit', 'Read', 'Glob', 'Grep'] } }),
  );
  await setWorkdirTrust(root, true);
  const rq = await apiContext();
  const project = await (
    await rq.post(`${API}/api/v1/graph/project`, {
      data: { name: `cmdlinks-${Date.now()}`, fs_storage_mount_path: root },
    })
  ).json();
  projectId = project.data.id;
  await rq.dispose();
});

test.afterAll(async () => {
  const rq = await apiContext();
  for (const id of seeded) {
    await rq.post(`${API}/api/v1/graph/agentic_process/${id}/stop`).catch(() => undefined);
    await rq.delete(`${API}/api/v1/graph/agentic_process/${id}`).catch(() => undefined);
  }
  await rq.delete(`${API}/api/v1/graph/project/${projectId}`).catch(() => undefined);
  await rq.dispose();
  await setWorkdirTrust(root, false).catch(() => undefined);
  await rm(root, { recursive: true, force: true });
  for (const dir of seededDirs) await rm(dir, { recursive: true, force: true });
  forgetNewChatMode();
});

async function newPage(
  browser: Browser,
  baseURL: string | undefined,
): Promise<{ context: BrowserContext; page: Page }> {
  const context = await browser.newContext({ baseURL, permissions: ['clipboard-read', 'clipboard-write'] });
  await context.addInitScript(() => {
    try {
      localStorage.setItem('llm-setup-modal-seen', 'true');
    } catch {
      /* no storage */
    }
  });
  const page = await context.newPage();
  // The tester's own browsers would make the list depend on the machine: one known profile.
  await page.route('**/api/v1/browser-profiles', (route) =>
    route.fulfill({
      json: {
        status: 'SUCCESS',
        data: {
          browsers: [
            { id: 'chrome', name: 'Google Chrome', profiles: [{ id: PROFILE.profile, name: 'Work', email: 'w@test' }] },
          ],
        },
      },
    }),
  );
  return { context, page };
}

/** The external terminal's requests, answered here instead of opening a Terminal window. */
function interceptExternal(page: Page): Array<Record<string, unknown>> {
  const bodies: Array<Record<string, unknown>> = [];
  void page.route('**/compute_node/*/open-terminal*', async (route) => {
    bodies.push(route.request().postDataJSON());
    await route.fulfill({ json: { status: 'SUCCESS', data: { command: '', cwd: null } } });
  });
  return bodies;
}

const menuItem = (page: Page, id: string) => page.getByTestId(`link-menu-${id}`);

async function chooseBrowser(page: Page, surface: Surface, form: Form, id: string): Promise<void> {
  await surface.rightClick(page, form);
  await menuItem(page, 'command-browser').hover();
  await menuItem(page, `command-browser-${id}`).click();
  await expect(page.getByTestId('link-menu')).toBeHidden();
}

async function pickMode(page: Page, surface: Surface, form: Form, mode: string): Promise<void> {
  await surface.rightClick(page, form);
  await menuItem(page, mode).click();
}

// ── The tests ─────────────────────────────────────────────────────────────────

const PROFILE_RE = new RegExp(`--browser chrome --profile '${PROFILE.profile}'`);

for (const surface of SURFACES) {
  test.describe(surface.name, () => {
    test.describe.configure({ mode: 'serial' });
    let context: BrowserContext;
    let page: Page;
    let external: Array<Record<string, unknown>>;
    let processId: string;
    let surfaceUrl = '';
    const back = async () => {
      if (page.url() !== surfaceUrl) await surface.open(page, processId);
    };

    test.beforeAll(async ({ browser }, info) => {
      ({ context, page } = await newPage(browser, info.project.use.baseURL));
      external = interceptExternal(page);
      processId = await seedSession();
      await surface.open(page, processId);
      surfaceUrl = page.url();
      // The last mode and browser are saved settings: start each surface from their defaults.
      await page.evaluate(async (sdkModule) => {
        const sdk = await import(sdkModule);
        sdk.instancePreferences.set(sdk.PrefKey.COMMAND_LINK_MODE, 'run-here');
        sdk.instancePreferences.set(sdk.PrefKey.COMMAND_LINK_BROWSER, null);
        sdk.instancePreferences.set(sdk.PrefKey.COMMAND_LINK_CONFIRM, true);
      }, sdkModule);
    });
    test.afterAll(async () => context?.close());

    test('every form is a command link; prose starting with ! is not', async () => {
      for (const form of surface.forms) {
        await surface.rightClick(page, form);
        await expect(page.getByTestId('link-menu')).toContainText(cmd(form).slice(2));
        await page.keyboard.press('Escape');
      }
      if (surface.name !== 'xterm')
        await expect(assistantTurn(page).locator('[data-link^="! Important"]')).toHaveCount(0);
    });

    test('menu: the command, every mode with the click marked, Browser ▸, Copy command', async () => {
      await surface.rightClick(page, 'line');
      for (const id of ['run-flowpad', 'run-external', 'command-browser', 'copy']) {
        await expect(menuItem(page, id)).toBeVisible();
      }
      if (surface.here) await expect(menuItem(page, 'run-here')).toHaveAttribute('data-default', 'true');
      else {
        await expect(menuItem(page, 'run-here')).toHaveCount(0);
        await expect(menuItem(page, 'run-flowpad')).toHaveAttribute('data-default', 'true');
      }
      await expect(menuItem(page, 'copy')).toHaveText(/Copy command/);
      await page.keyboard.press('Escape');
    });

    test("nothing runs before approval: Cancel runs nothing; Run + Don't ask again is saved", async () => {
      const before = (await runs('line')).length;
      await surface.click(page, 'line');
      const dialog = page.getByTestId('command-confirm');
      await expect(dialog).toBeVisible();
      await expect(page.getByTestId('command-confirm-command')).toHaveText('sh mark.sh line');
      await expect(dialog).toContainText(surface.here ? "in this chat's session" : 'in a new Flowpad terminal');
      await page.getByTestId('command-confirm-cancel').click();
      await expect(dialog).toBeHidden();
      expect(page.url()).toBe(surfaceUrl);

      await surface.click(page, 'line');
      await page.getByTestId('command-confirm-dont-ask').click();
      await page.getByTestId('command-confirm-confirm').click();
      await expectRan('line', before);
      // Exactly one run: the cancelled click never ran.
      expect((await runs('line')).length).toBe(before + 1);
      const saved = await page.evaluate(async (sdkModule) => {
        const sdk = await import(sdkModule);
        return sdk.instancePreferences.get(sdk.PrefKey.COMMAND_LINK_CONFIRM);
      }, sdkModule);
      expect(saved).toBe(false);
      await back();
    });

    test('click runs in chat by default: real Claude Code shell mode runs it, no new tab', async () => {
      // The approval dialog is the previous test's subject. Saved here too, so this test can run on its own.
      await page.evaluate(async (sdkModule) => {
        const sdk = await import(sdkModule);
        sdk.instancePreferences.set(sdk.PrefKey.COMMAND_LINK_CONFIRM, false);
      }, sdkModule);
      if (!surface.here) {
        // Print mode has no shell mode: the same click runs it in a Flowpad terminal instead.
        for (const form of surface.forms) {
          const before = (await runs(form)).length;
          await surface.click(page, form);
          await expectRan(form, before);
          await back();
        }
        return;
      }
      const since = new Date().toISOString();
      for (const form of surface.forms) {
        const before = (await runs(form)).length;
        await surface.click(page, form);
        await expectRan(form, before);
        expect(page.url()).toBe(surfaceUrl);
      }
      // Claude Code recorded each as its own shell input, never as a message to the model.
      await expect.poll(() => shellInputs(processId, since)).toBe(surface.forms.length);
      const asPrompt = (await transcriptRows(processId)).filter(
        (row) => row.type === 'user' && /^!?\s*sh mark\.sh/.test(String(row.message?.content)),
      );
      expect(asPrompt).toEqual([]);
    });

    test('menu: Run in Flowpad terminal runs it in a new terminal tab, and becomes the click', async () => {
      const before = (await runs('line')).length;
      await pickMode(page, surface, 'line', 'run-flowpad');
      await expect(page).toHaveURL(/\/dock\/shell\/shell-/);
      await expectRan('line', before);
      await back();
      const next = (await runs('quoted')).length;
      await surface.click(page, 'quoted');
      await expect(page).toHaveURL(/\/dock\/shell\/shell-/);
      await expectRan('quoted', next);
      await back();
      await surface.rightClick(page, 'line');
      await expect(menuItem(page, 'run-flowpad')).toHaveAttribute('data-default', 'true');
      await page.keyboard.press('Escape');
    });

    test('menu: Run in external terminal opens one on this machine, in the session folder', async () => {
      external.length = 0;
      await pickMode(page, surface, 'line', 'run-external');
      await expect.poll(() => external.length).toBe(1);
      expect(external[0]).toEqual({ command: `sh mark.sh line`, cwd: root });
      expect(page.url()).toBe(surfaceUrl);
    });

    test('Browser ▸ profile reaches every mode as BROWSER; System default leaves it out', async () => {
      await chooseBrowser(page, surface, 'line', `${PROFILE.browser}-${PROFILE.profile}`);
      let before = 0;
      if (surface.here) {
        before = (await runs('inline')).length;
        await pickMode(page, surface, 'inline', 'run-here');
        await expectRan('inline', before, PROFILE_RE);
      }
      // run-flowpad
      before = (await runs('line')).length;
      await pickMode(page, surface, 'line', 'run-flowpad');
      await expectRan('line', before, PROFILE_RE);
      await back();
      // run-external
      external.length = 0;
      await pickMode(page, surface, 'line', 'run-external');
      await expect.poll(() => external.length).toBe(1);
      expect(external[0]).toEqual({ command: `sh mark.sh line`, cwd: root, browser: PROFILE });
      // System default
      await chooseBrowser(page, surface, 'line', 'default');
      before = (await runs('quoted')).length;
      await pickMode(page, surface, 'quoted', surface.here ? 'run-here' : 'run-flowpad');
      await expectRan('quoted', before, '');
      await back();
    });

    test('Copy command copies it without the !', async () => {
      // The form run last: on a terminal it is still on screen.
      await surface.rightClick(page, 'quoted');
      await menuItem(page, 'copy').click();
      await expect.poll(() => page.evaluate(() => navigator.clipboard.readText())).toBe('sh mark.sh quoted');
    });
  });
}
