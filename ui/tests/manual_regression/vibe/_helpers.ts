import { expect, type APIRequestContext, type Page } from '@playwright/test';
import { spawn } from 'node:child_process';
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { createServer as createNetServer } from 'node:net';
import { tmpdir } from 'node:os';
import path from 'node:path';

import { apiBase } from '../_shared/api';

export const API = apiBase();

export interface VibeFixture {
  root: string;
  projectId: string;
  processId: string;
}

async function successfulData(
  response: Awaited<ReturnType<APIRequestContext['post']>>,
): Promise<Record<string, unknown>> {
  expect(response.status()).toBe(200);
  const body = await response.json();
  expect(body.status).toBe('SUCCESS');
  expect(body.data).toBeTruthy();
  return body.data as Record<string, unknown>;
}

export async function createVibeFixture(
  request: APIRequestContext,
  label: string,
): Promise<VibeFixture> {
  const root = mkdtempSync(path.join(tmpdir(), `flowpad-${label}-`));
  const project = await successfulData(
    await request.post(`${API}/api/v1/graph/project`, {
      data: { name: path.basename(root), fs_storage_mount_path: root },
    }),
  );
  const process = await successfulData(
    await request.post(`${API}/api/v1/graph/agentic_process`, {
      data: {
        name: `${label} process`,
        project_id: project.id,
        workdir: root,
        worker_type: 'claude_code',
        visible: false,
        pty_mode: false,
      },
    }),
  );
  return { root, projectId: String(project.id), processId: String(process.id) };
}

export async function destroyVibeFixture(
  request: APIRequestContext,
  fixture: VibeFixture,
): Promise<void> {
  await request.delete(`${API}/api/v1/graph/agentic_process/${fixture.processId}`).catch(() => undefined);
  await request.delete(`${API}/api/v1/graph/project/${fixture.projectId}`).catch(() => undefined);
  rmSync(fixture.root, { recursive: true, force: true });
}

export async function showPath(
  request: APIRequestContext,
  processId: string,
  filePath: string,
): Promise<Record<string, unknown>> {
  return successfulData(
    await request.post(`${API}/api/v1/graph/agentic_process/${processId}/show`, {
      data: { path: filePath },
    }),
  );
}

export async function showTypeId(
  request: APIRequestContext,
  processId: string,
  typeid: string,
): Promise<Record<string, unknown>> {
  return successfulData(
    await request.post(`${API}/api/v1/graph/agentic_process/${processId}/show`, {
      data: { typeid },
    }),
  );
}

export async function showPort(
  request: APIRequestContext,
  processId: string,
  port: number,
): Promise<Record<string, unknown>> {
  return successfulData(
    await request.post(`${API}/api/v1/graph/agentic_process/${processId}/show`, {
      data: { port },
    }),
  );
}

export async function openVibe(page: Page, processId: string): Promise<void> {
  await page.addInitScript(() => {
    try {
      localStorage.setItem('llm-setup-modal-seen', 'true');
    } catch {
      /* sandboxed frame (mcp-ui): no storage, and nothing there needs the flag */
    }
  });
  await page.goto(`/dock/vibe/agentic_process-${processId}`);
  // Deliberately NOT asserting the URL stayed on the process dock. The display is
  // an address now, so a cold landing on a process that already has a pin is
  // redirected to that pin (`restoreDisplayRedirect`) — which is the point. What
  // must hold either way is that the workspace mounted.
  // The session pane is the chat (its New control) or, for a session run as a terminal, the terminal.
  await expect(page.locator('[data-testid="entity-execution-new"]:visible, .xterm-screen:visible').first()).toBeVisible();
  await expect(page.getByTestId('workspace-display-tab')).toBeVisible();
}

/** The process's own dock URL — where the square Display header navigates.
 * A Vibe workspace is a HOST TAB with its own view type (71e9272c6): the path
 * says Vibe, so no `?viewMode=` rides on it. */
export function processUrlRe(processId: string): RegExp {
  return new RegExp(`/dock/vibe/agentic_process-${processId}(\\?|$)`);
}

/** The address a shown target takes inside a workspace. */
export function displayUrlRe(projectId: string, processId: string, tail = ''): RegExp {
  return new RegExp(
    `/dock/project/${projectId}/process/agentic_process-${processId}/display/${tail}`,
  );
}

/**
 * Seed a chat to come BACK to, and scope its project: a process_type=chat
 * session with a non-null last_active_at, visited once. `openVibe` is
 * load-bearing — the visit is what opens (and stamps) its tab and puts its
 * project in scope, so the top bar's "Back to tabs" has a tab to return to.
 */
export async function seedLastVibeChat(
  request: APIRequestContext,
  page: Page,
  label: string,
): Promise<VibeFixture> {
  const fixture = await createVibeFixture(request, label);
  await request.put(`${API}/api/v1/graph/agentic_process/${fixture.processId}`, { data: { process_type: 'chat' } });
  await request.post(`${API}/api/v1/graph/agentic_process/${fixture.processId}/activate`, { data: {} });
  await openVibe(page, fixture.processId);
  return fixture;
}

/**
 * Register a web app the way an agent does: an Artifact plus a local Deployment on
 * `port`, then a `kind: "app"` show.
 *
 * The distinction this exercises is the point of `ViewType.APP`: `showPort` pins a
 * bare port, which is a different (and weaker) address — the artifact survives a
 * restart, a rebuild, and a switch from a dev server to built output; the port does
 * not. Returns the created artifact id.
 */
export async function registerWebappArtifact(
  request: APIRequestContext,
  processId: string,
  artifactPath: string,
  port: number,
  name: string,
): Promise<string> {
  const data = await successfulData(
    await request.post(`${API}/api/v1/graph/agentic_process/${processId}/register-webapp-artifact`, {
      data: { path: artifactPath, port, name, show: true },
    }),
  );
  return String((data.artifact as { id: string }).id);
}

/**
 * Serve `html` from `folder` as a REAL child process whose cwd is that folder.
 *
 * `register-webapp-artifact` checks a handed-in port against what listens on it
 * (`app_ports.stranger_on`): a listener whose cwd is outside the app folder is
 * "another program", and the registration is refused. A server inside the test
 * process (cwd = the runner) can never pass that check, so an app fixture must be
 * the folder's own server, the way a real dev server is.
 */
export async function serveFolderApp(
  folder: string,
  html: string,
): Promise<{ port: number; close: () => Promise<void> }> {
  writeFileSync(path.join(folder, 'index.html'), html, 'utf8');
  const port = await new Promise<number>((resolve, reject) => {
    const probe = createNetServer();
    probe.once('error', reject);
    probe.listen(0, '127.0.0.1', () => {
      const address = probe.address();
      probe.close(() => (address && typeof address !== 'string' ? resolve(address.port) : reject(new Error('no port'))));
    });
  });
  const child = spawn('python3', ['-m', 'http.server', String(port), '--bind', '127.0.0.1'], {
    cwd: folder,
    stdio: 'ignore',
  });
  await expect
    .poll(async () => {
      try {
        return (await fetch(`http://127.0.0.1:${port}/`)).status;
      } catch {
        return 0;
      }
    })
    .toBe(200);
  return {
    port,
    close: () =>
      new Promise<void>((resolve) => {
        if (child.exitCode !== null) return resolve();
        child.once('exit', () => resolve());
        child.kill();
      }),
  };
}

/** `flow show app <artifact-id>` over the wire. */
export async function showApp(
  request: APIRequestContext,
  processId: string,
  artifactId: string,
): Promise<Record<string, unknown>> {
  return successfulData(
    await request.post(`${API}/api/v1/graph/agentic_process/${processId}/show`, {
      data: { artifact_id: artifactId },
    }),
  );
}

export interface TabRow {
  id: string;
  pointer?: string;
  target_id?: string;
  parent_tab_id?: string | null;
}

/** Every tab row on the instance (`tab/list_all`). */
export async function listTabs(request: APIRequestContext): Promise<TabRow[]> {
  return (await (await request.get(`${API}/api/v1/graph/tab/list_all`)).json()).data?.tabs ?? [];
}

/**
 * The child tabs of a workspace's process tab: each shown target is an ordinary
 * child of it.
 */
export function displayChildren(tabs: TabRow[], processId: string): TabRow[] {
  const host = tabs.find((t) => t.target_id === processId && !t.parent_tab_id);
  return host ? tabs.filter((t) => t.parent_tab_id === host.id) : [];
}
