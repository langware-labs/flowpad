/**
 * Deterministic browser coverage for the Vibe Workspace matrix.
 * Source: vibe_workspace_matrix.md
 *
 * Natural-language creation/run quality remains a live-Claude matrix. These
 * tests guard the product-owned rails beneath it: canonical workspace routing,
 * one-tab identity, `flow show` target rendering/history/restore, and the
 * project-local skill/image viewers. They require no model response.
 */
import { expect, test, type APIRequestContext } from '@playwright/test';
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { createServer } from 'node:http';
import path from 'node:path';

import {
  API,
  displayChildren,
  listTabs,
  serveFolderApp,
  createVibeFixture,
  destroyVibeFixture,
  displayUrlRe,
  openVibe,
  processUrlRe,
  registerWebappArtifact,
  seedLastVibeChat,
  showApp,
  showPath,
  showPort,
  showTypeId,
} from './_helpers';

/** Create a markdown in the fixture project and append a grep-able marker to its
 * file. Shared by the VW-17/18 and VW-19/20 suites — one definition, one drift
 * point; each suite passes its own fixture project and cleanup list. */
async function seedMarkedMarkdown(
  request: APIRequestContext,
  projectId: string,
  createdIds: string[],
  name: string,
  marker: string,
): Promise<{ id: string; asset_ref: string }> {
  const response = await request.post(`${API}/api/v1/graph/project/${projectId}/markdown`, {
    data: { name },
  });
  expect(response.status()).toBe(200);
  const entity = (await response.json()).data as { id: string; asset_ref: string };
  createdIds.push(entity.id);
  const scaffold = readFileSync(entity.asset_ref, 'utf8');
  writeFileSync(entity.asset_ref, `${scaffold}\n# ${marker}\n`, 'utf8');
  return entity;
}

test.describe('Claude Vibe Workspace browser matrix', () => {
  test('VW-01/VW-15: legacy display links canonicalize to one Vibe workspace tab', async ({ page, request }) => {
    const fixture = await createVibeFixture(request, 'vibe-entry');
    try {
      await page.addInitScript(() => {
        try {
          localStorage.setItem('llm-setup-modal-seen', 'true');
        } catch {
          /* sandboxed frame (mcp-ui): no storage, and nothing there needs the flag */
        }
      });
      await page.goto(`/dock/display/agentic_process-${fixture.processId}?viewMode=vibe&matrix=legacy`);

      await expect(page).toHaveURL(processUrlRe(fixture.processId));
      expect(new URL(page.url()).searchParams.get('matrix')).toBe('legacy');
      await expect(page.locator('[data-testid="entity-execution-new"]:visible')).toBeVisible();
      await expect(page.getByTestId('workspace-display-tab')).toHaveAttribute('aria-current', 'true');
      await expect(page.getByTestId('vibe-switch')).toHaveAttribute('data-state', 'in');

      const processTabs = (await listTabs(request)).filter((tab) => tab.target_id === fixture.processId);
      expect(processTabs).toHaveLength(1);
      expect(processTabs[0].parent_tab_id ?? null).toBeNull();
      expect(JSON.parse(processTabs[0].pointer!)).toMatchObject({ viewType: 'vibe' });
    } finally {
      await destroyVibeFixture(request, fixture);
    }
  });

  test('VW-02/VW-03/VW-07/VW-14: shown files render, history is newest-first, and Display restores', async ({
    page,
    request,
  }) => {
    const fixture = await createVibeFixture(request, 'vibe-display-files');
    try {
      const docs = path.join(fixture.root, 'docs');
      const publicDir = path.join(fixture.root, 'public');
      mkdirSync(docs, { recursive: true });
      mkdirSync(publicDir, { recursive: true });
      const markdownPath = path.join(docs, 'open-me.md');
      const htmlPath = path.join(publicDir, 'open-me.html');
      writeFileSync(markdownPath, '# VW02_MARKDOWN_READY\n', 'utf8');
      writeFileSync(
        htmlPath,
        '<!doctype html><button id="activate" onclick="this.textContent=\'VW03_HTML_CLICKED\'">VW03_HTML_READY</button>',
        'utf8',
      );

      await showPath(request, fixture.processId, markdownPath);
      await showPath(request, fixture.processId, htmlPath);
      await openVibe(page, fixture.processId);

      // Restore is a redirect now: a cold landing on the process URL lands on the
      // NEWEST pin's own address, rather than rehydrating it into pane state.
      await expect(page).toHaveURL(displayUrlRe(fixture.projectId, fixture.processId));
      const htmlPreview = page.getByTestId('html-preview');
      await expect(htmlPreview).toBeVisible();
      const htmlFrame = page.frameLocator('[data-testid="html-preview"]');
      await expect(htmlFrame.locator('#activate')).toHaveText('VW03_HTML_READY');
      await htmlFrame.locator('#activate').click();
      await expect(htmlFrame.locator('#activate')).toHaveText('VW03_HTML_CLICKED');

      await page.getByTestId('display-history').click();
      const history = page.getByTestId('display-history-row');
      await expect(history).toHaveCount(2);
      await expect(history.nth(0)).toContainText('open-me.html');
      await expect(history.nth(1)).toContainText('open-me.md');
      await history.nth(1).click();
      // A document shown from a workspace carries its host in the URL:
      // `/dock/project/<P>/process/<typeid>/display/<tail>` (DockPointer
      // HOST_PARAM) — the document's identity is still the editor tail.
      await expect(page).toHaveURL(displayUrlRe(fixture.projectId, fixture.processId, 'editor/markdown/'));
      await expect(page.getByText('VW02_MARKDOWN_READY')).toBeVisible();
      await expect(page.getByTestId('workspace-child-strip')).toBeVisible();

      // VW-22: the square Display header navigates to the process, and entering
      // the process ALWAYS restores its last-shown item — no once-per-session
      // memory (7505e8574, FLOWPAD-2096). So from an older history entry it lands
      // on the newest show (the HTML), not on the bare process.
      await page.getByTestId('workspace-display-tab').click();
      await expect(page).toHaveURL(displayUrlRe(fixture.projectId, fixture.processId, 'editor/html/'));
      // The shown page SURVIVED the switch (FLOWPAD-2305): same live document, so the
      // click from above still holds. Only a hard reload (below) starts it fresh.
      await expect(htmlFrame.locator('#activate')).toHaveText('VW03_HTML_CLICKED');

      // A hard reload is a new session, so restore fires again and returns the
      // user to the deliverable.
      await page.reload();
      await expect(page).toHaveURL(displayUrlRe(fixture.projectId, fixture.processId));
      await expect(htmlFrame.locator('#activate')).toHaveText('VW03_HTML_READY');
    } finally {
      await destroyVibeFixture(request, fixture);
    }
  });

  test('VW-04/VW-05/VW-06: one running app target remains interactive and refreshes in place', async ({
    page,
    request,
  }) => {
    const fixture = await createVibeFixture(request, 'vibe-running-app');
    let marker = 'VW04_EXISTING_APP';
    let countStep = 1;
    const server = createServer((_request, response) => {
      response.setHeader('Content-Type', 'text/html');
      response.end(
        `<!doctype html>
        <p id="marker">${marker}</p>
        <button id="count" onclick="this.textContent=String(Number(this.textContent)+${countStep})">0</button>`,
      );
    });
    try {
      await new Promise<void>((resolve, reject) => {
        server.once('error', reject);
        server.listen(0, '127.0.0.1', resolve);
      });
      const address = server.address();
      if (!address || typeof address === 'string') throw new Error('app fixture has no TCP port');
      await showPort(request, fixture.processId, address.port);
      await openVibe(page, fixture.processId);

      // A shown port is registered as a ServiceEndpoint and rendered by the app
      // dock (2ff1abbb4); its frame is `vibe-app-frame`, as in VW-25.
      const app = page.frameLocator('[data-testid="vibe-app-frame"]');
      await expect(app.locator('#marker')).toHaveText('VW04_EXISTING_APP');
      await app.locator('#count').click();
      await expect(app.locator('#count')).toHaveText('1');

      marker = 'VW06_VERSION_TWO';
      countStep = 2;
      await page.reload();
      await expect(app.locator('#marker')).toHaveText('VW06_VERSION_TWO');
      await app.locator('#count').click();
      await expect(app.locator('#count')).toHaveText('2');

      const process = (await (await request.get(`${API}/api/v1/graph/agentic_process/${fixture.processId}`)).json())
        .data;
      expect(process.context_data.display_stack).toHaveLength(1);
      // The port was registered as an endpoint; the display holds THAT, not the port.
      expect(process.context_data.last_shown).toMatchObject({ kind: 'app', runtime: 'dev' });
      expect(String(process.context_data.last_shown.typeid)).toMatch(/^service_endpoint-/);
    } finally {
      await new Promise<void>((resolve) => server.close(() => resolve()));
      await destroyVibeFixture(request, fixture);
    }
  });

  test('VW-08/VW-09/VW-13: project skill and image targets use their real viewers and survive reload', async ({
    page,
    request,
  }) => {
    const fixture = await createVibeFixture(request, 'vibe-skill-image');
    try {
      const skillResponse = await request.post(`${API}/api/v1/graph/project/${fixture.projectId}/skill`, {
        data: { name: 'vibe-qa-greeter' },
      });
      expect(skillResponse.status()).toBe(200);
      const skill = (await skillResponse.json()).data;
      const skillDir = String(skill.asset_ref).replace(/\/SKILL\.md$/, '');
      mkdirSync(path.join(skillDir, 'references'), { recursive: true });
      writeFileSync(
        path.join(skillDir, 'SKILL.md'),
        '---\nname: vibe-qa-greeter\ndescription: QA greeter\n---\n\nVIBE_GREETER_RAN\n',
        'utf8',
      );
      writeFileSync(path.join(skillDir, 'references', 'checklist.md'), 'VW09_REFERENCE\n', 'utf8');

      await showTypeId(request, fixture.processId, `skill-${skill.id}`);
      await openVibe(page, fixture.processId);
      await expect(page.getByText('VIBE_GREETER_RAN')).toBeVisible();
      await expect(page.getByText(/File is missing/i)).toHaveCount(0);
      await page.reload();
      await expect(page.getByText('VIBE_GREETER_RAN')).toBeVisible();

      const imagePath = path.join(fixture.root, 'vibe-dog.png');
      writeFileSync(
        imagePath,
        Buffer.from(
          'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAusB9Y9Z4xQAAAAASUVORK5CYII=',
          'base64',
        ),
      );
      await showPath(request, fixture.processId, imagePath);
      // Await the show LANDING before reloading. A show is a navigation now, so a
      // reload fired in the same breath reloads the previous address — the display
      // no longer re-derives itself from `last_shown` on every mount, which is what
      // used to paper over this race.
      const image = page.getByTestId('media-viewer-image');
      await expect(image).toBeVisible();
      await page.reload();
      await expect(image).toBeVisible();
      expect(await image.evaluate((node: HTMLImageElement) => node.naturalWidth)).toBeGreaterThan(0);
      await page.reload();
      await expect(page.getByTestId('media-viewer-image')).toBeVisible();
    } finally {
      await destroyVibeFixture(request, fixture);
    }
  });

  test('VW-17/VW-18: asset entry stays URL-first and updates live', async ({ page, request }) => {
    const fixture = await createVibeFixture(request, 'vibe-asset-origin');
    const createdIds: string[] = [];
    let discussProcessId: string | null = null;
    try {
      const source = await seedMarkedMarkdown(
        request,
        fixture.projectId,
        createdIds,
        'vibe-origin-source',
        'VW17_ORIGINAL',
      );

      await page.addInitScript(() => {
        try {
          localStorage.setItem('llm-setup-modal-seen', 'true');
        } catch {
          /* sandboxed frame (mcp-ui): no storage, and nothing there needs the flag */
        }
      });
      // A project's document outside its project (the bare `/dock/assets/…` form)
      // is the GLOBAL assets scope. Discuss is the viewer's Vibe switch
      // (983df222b) and needs no tab project: the chat runs in the doc's project,
      // else the active one, else a chat-scratch folder — so it is offered, enabled.
      await page.goto(`/dock/assets/editor/markdown/typeid/markdown-${source.id}?viewMode=standard`);
      const globalDiscuss = page.getByTestId('vibe-switch');
      await expect(globalDiscuss).toHaveCount(1);
      await expect(globalDiscuss).toBeEnabled();

      // Opened inside its project — the address the app itself places a project's
      // document at (`rebaseAssetsOntoProject`: /dock/project/<P>/<editor tail>).
      await page.goto(
        `/dock/project/${fixture.projectId}/editor/markdown/typeid/markdown-${source.id}?viewMode=standard`,
      );
      // The file's identity lives in the top bar's current crumb (the editor
      // has no header row of its own); the navigator tree also lists the file
      // under more than one root, so a bare text match is ambiguous.
      const crumb = page.getByTestId('top-nav-crumb-details-trigger');
      await expect(crumb).toHaveAttribute('title', 'vibe-origin-source.md');
      // Discuss is the viewer's Vibe switch; the top bar carries no Discuss action.
      await expect(page.getByTestId('vibe-switch')).toBeVisible();
      await expect(page.getByTestId('asset-discuss-in-vibe')).toHaveCount(0);
      expect(await page.locator('[data-panel-id="asset-vibe-chat"]').getAttribute('data-panel-size')).toBe('0.0');
      expect(await page.locator('[data-panel-id="asset-vibe-content"]').getAttribute('data-panel-size')).toBe('100.0');
      const before = new URL(page.url());
      await page.getByTestId('vibe-switch').click();

      // Chat opens a Vibe HOST tab with the document as its child (`enterVibe({ doc })`): the document keeps its own editor tail, now
      // addressed under the session that discusses it.
      const tail = before.pathname.slice(`/dock/project/${fixture.projectId}/`.length);
      await expect(page).toHaveURL(
        new RegExp(
          `/dock/project/${fixture.projectId}/process/agentic_process-[0-9a-f-]+/display/${tail}\\?.*viewMode=vibe`,
        ),
      );
      discussProcessId = new URL(page.url()).pathname.match(/\/process\/agentic_process-([0-9a-f-]+)\/display\//)![1];
      // No chat about this document existed, so one was created FOR it — in the
      // document's project, targeted at the document — not borrowed from the
      // project's unrelated session.
      expect(discussProcessId).not.toBe(fixture.processId);
      const host = (await (await request.get(`${API}/api/v1/graph/agentic_process/${discussProcessId}`)).json()).data;
      expect(host.project_id).toBe(fixture.projectId);
      expect(host.target_typeid_str).toContain(source.id);
      // The chat beside the document is that session (nothing left to start),
      // and the document is a child of its workspace.
      await expect(page.locator('[data-testid="entity-execution-new"]:visible')).toBeVisible();
      await expect(page.getByTestId('vibe-start-new-chat')).toHaveCount(0);
      await expect(crumb).toHaveAttribute('title', 'vibe-origin-source.md');
      await expect(page.getByTestId('workspace-child-strip')).toBeVisible();
      expect(await page.locator('[data-panel-id="asset-vibe-chat"]').getAttribute('data-panel-size')).toBe('36.0');
      expect(await page.locator('[data-panel-id="asset-vibe-content"]').getAttribute('data-panel-size')).toBe('64.0');

      writeFileSync(source.asset_ref, `${readFileSync(source.asset_ref, 'utf8')}\n# VW18_LIVE_UPDATE\n`, 'utf8');
      const reindex = await request.post(`${API}/api/v1/graph/compute_node/@local/fs-records/invalidate`, {
        data: { paths: [source.asset_ref], deleted_paths: [] },
      });
      expect(reindex.status()).toBe(200);
      await expect(page.getByText('VW18_LIVE_UPDATE')).toBeVisible();
    } finally {
      if (discussProcessId) {
        await request.delete(`${API}/api/v1/graph/agentic_process/${discussProcessId}`).catch(() => undefined);
      }
      for (const id of createdIds) {
        await request.delete(`${API}/api/v1/graph/markdown/${id}`).catch(() => undefined);
      }
      await destroyVibeFixture(request, fixture);
    }
  });

  test('VW-19/VW-20: shown related assets pin in the Display and reopen as workspace children', async ({
    page,
    request,
  }) => {
    const fixture = await createVibeFixture(request, 'vibe-asset-related');
    const createdIds: string[] = [];
    try {
      const source = await seedMarkedMarkdown(
        request,
        fixture.projectId,
        createdIds,
        'vibe-origin-source',
        'VW17_ORIGINAL',
      );
      const related = await seedMarkedMarkdown(
        request,
        fixture.projectId,
        createdIds,
        'vibe-origin-related',
        'VW20_RELATED',
      );

      // A `flow show` steers only the workspace of the process that shows, and it
      // does so by NAVIGATING: the URL becomes the target's own display address,
      // named by the host (`.../process/<typeid>/display/...`). Each shown target is
      // an ordinary child tab of the process; a prior one reopens from the history
      // popover at the same address.
      const hosted = (id: string) =>
        new RegExp(
          `/dock/project/${fixture.projectId}/process/agentic_process-${fixture.processId}/display/editor/markdown/typeid/markdown-${id}`,
        );
      await openVibe(page, fixture.processId);
      await showTypeId(request, fixture.processId, `markdown-${source.id}`);
      await expect(page.getByText('VW17_ORIGINAL')).toBeVisible();
      await expect(page).toHaveURL(hosted(source.id));

      await showTypeId(request, fixture.processId, `markdown-${related.id}`);
      await expect(page.getByText('VW20_RELATED')).toBeVisible();
      await expect(page).toHaveURL(hosted(related.id));
      await expect(page.locator('[data-testid="entity-execution-new"]:visible')).toBeVisible();

      await page.getByTestId('display-history').click();
      const history = page.getByTestId('display-history-row');
      await expect(history).toHaveCount(2);
      // Entity targets are listed as `<type> · <id8>`, newest first.
      await expect(history.nth(0)).toContainText(related.id.slice(0, 8));
      await expect(history.nth(1)).toContainText(source.id.slice(0, 8));
      await history.nth(1).click();
      await expect(page).toHaveURL(hosted(source.id));
      await expect(page.getByText('VW17_ORIGINAL')).toBeVisible();
      await expect(page.getByTestId('workspace-child-strip')).toBeVisible();
      // Both shown documents are children of the process tab.
      const children = displayChildren(await listTabs(request), fixture.processId);
      for (const id of [source.id, related.id]) {
        expect(children.some((t) => (t.pointer ?? '').includes(id))).toBe(true);
      }
      await page.reload();
      await expect(page.getByText('VW17_ORIGINAL')).toBeVisible();
      await expect(page.locator('[data-testid="entity-execution-new"]:visible')).toBeVisible();
      expect(await page.locator('[data-panel-id="asset-vibe-chat"]').getAttribute('data-panel-size')).toBe('36.0');
      expect(await page.locator('[data-panel-id="asset-vibe-content"]').getAttribute('data-panel-size')).toBe('64.0');
    } finally {
      for (const id of createdIds) {
        await request.delete(`${API}/api/v1/graph/markdown/${id}`).catch(() => undefined);
      }
      await destroyVibeFixture(request, fixture);
    }
  });
  test('VW-21/VW-23/VW-24: the display is an address — each show a child, Back-safe, nothing to promote', async ({
    page,
    request,
  }) => {
    const fixture = await createVibeFixture(request, 'vibe-display-address');
    try {
      const docs = path.join(fixture.root, 'docs');
      mkdirSync(docs, { recursive: true });
      const first = path.join(docs, 'vw21-first.md');
      const second = path.join(docs, 'vw21-second.md');
      writeFileSync(first, '# VW21_FIRST\n', 'utf8');
      writeFileSync(second, '# VW21_SECOND\n', 'utf8');

      await openVibe(page, fixture.processId);
      await expect(page).toHaveURL(processUrlRe(fixture.processId));

      // VW-21: a show NAVIGATES. The URL names the deliverable, hosted by the process.
      await showPath(request, fixture.processId, first);
      await expect(page).toHaveURL(displayUrlRe(fixture.projectId, fixture.processId));
      await expect(page.getByText('VW21_FIRST')).toBeVisible();
      // The address names the RESOLVED target, not the path: a shown file that the
      // display verb indexed resolves to its entity, so assertions compare URLs
      // rather than filenames.
      const firstUrl = page.url();

      await showPath(request, fixture.processId, second);
      await expect(page.getByText('VW21_SECOND')).toBeVisible();
      const secondUrl = page.url();
      expect(secondUrl).not.toBe(firstUrl);
      await expect(page).toHaveURL(displayUrlRe(fixture.projectId, fixture.processId));
      const secondLeaf = new URL(secondUrl).pathname.split('/display/')[1].split('/').pop()!;

      // ONE process row; each shown target is an ordinary child of it, and no
      // retired re-pointing row (`workspaceActive|<host>`) survives.
      const tabs = await listTabs(request);
      const processTabs = tabs.filter((t) => t.target_id === fixture.processId && !t.parent_tab_id);
      expect(processTabs).toHaveLength(1);
      expect(displayChildren(tabs, fixture.processId).some((t) => (t.pointer ?? '').includes(secondLeaf))).toBe(true);
      expect(tabs.filter((t) => (t.pointer ?? '').includes('workspaceActive|'))).toHaveLength(0);

      // VW-23: Back returns to the first show and Forward to the second (Back-safe).
      await page.goBack();
      await expect(page).toHaveURL(firstUrl);
      await page.goForward();
      await expect(page).toHaveURL(secondUrl);

      // VW-24: there is nothing to promote — a shown document is ALREADY its own child
      // tab of the workspace, so the display chrome offers no "open in tab".
      await expect(page.getByTestId('display-open-in-tab')).toHaveCount(0);
      expect(
        displayChildren(await listTabs(request), fixture.processId).some((t) => (t.pointer ?? '').includes(secondLeaf)),
      ).toBe(true);
    } finally {
      await destroyVibeFixture(request, fixture);
    }
  });
  test('VW-25/VW-26: an app is addressed by its artifact, and the host is vibe-only', async ({ page, request }) => {
    const fixture = await createVibeFixture(request, 'vibe-app-address');
    let server: { port: number; close: () => Promise<void> } | null = null;
    try {
      server = await serveFolderApp(fixture.root, '<!doctype html><p id="marker">VW25_APP_READY</p>');

      const artifactId = await registerWebappArtifact(
        request,
        fixture.processId,
        fixture.root,
        server.port,
        'vw25-app',
      );
      await openVibe(page, fixture.processId);

      // VW-25: the ARTIFACT is the address. The port is deliberately absent — it is
      // a companion of the dev runtime, re-resolved on load, so a server that dies
      // between visits never becomes the app's identity.
      await expect(page).toHaveURL(new RegExp(`/dock/app/artifact-${artifactId}`));
      await expect(page).not.toHaveURL(/[?&]port=/);
      const app = page.frameLocator('[data-testid="vibe-app-frame"]');
      await expect(app.locator('#marker')).toHaveText('VW25_APP_READY');

      // Re-showing the same app is idempotent, and still one row.
      await showApp(request, fixture.processId, artifactId);
      await expect(app.locator('#marker')).toHaveText('VW25_APP_READY');
      const displays = displayChildren(await listTabs(request), fixture.processId).filter((t) =>
        (t.pointer ?? '').includes(`artifact-${artifactId}`),
      );
      expect(displays).toHaveLength(1);

      // VW-26: turning Vibe OFF re-points the session's one tab to what it runs as
      // — a chat here (`exitVibe`): no host survives, and the shown app
      // is carried out of the workspace as a top-level tab of its own. It runs as a
      // chat, so Chat is the lit segment.
      await expect(page.locator('[data-testid="session-surface-chat"]:visible').first()).toHaveAttribute(
        'aria-checked',
        'true',
      );
      await page.getByTestId('vibe-switch').click();
      await expect(page).not.toHaveURL(/[?&]host=/);
      await expect(page).toHaveURL(new RegExp(`/dock/shell/agentic_process-${fixture.processId}`));
      await expect
        .poll(async () =>
          (await listTabs(request))
            .filter((t) => (t.pointer ?? '').includes(`artifact-${artifactId}`))
            .map((t) => t.parent_tab_id ?? null),
        )
        .toEqual([null]);
    } finally {
      await server?.close();
      await destroyVibeFixture(request, fixture);
    }
  });
  test('VW-27: Vibe in and out is one switch — nested tabs come out and go back in', async ({ page, request }) => {
    const fixture = await createVibeFixture(request, 'vibe-in-out');
    try {
      const doc = path.join(fixture.root, 'vw27.md');
      writeFileSync(doc, '# VW27_DOC\n', 'utf8');
      // The one on screen: a session tab kept alive behind the workspace keeps its own, hidden.
      const sw = page.locator('[data-testid="vibe-switch"]:visible');
      const docRows = async () =>
        (await listTabs(request)).filter((t) => (t.pointer ?? '').includes(`|@agentic_process-${fixture.processId}`));
      const nested = async () => (await docRows()).map((t) => !!t.parent_tab_id);

      await openVibe(page, fixture.processId);
      await showPath(request, fixture.processId, doc);
      await expect(page.getByText('VW27_DOC')).toBeVisible();
      await expect(sw).toHaveAttribute('data-state', 'in');
      await expect(sw).toHaveAttribute('aria-label', 'Exit Vibe mode');
      // Inside Vibe there is ONE exit: the file carries no switch of its own.
      await expect(sw).toHaveCount(1);
      await expect.poll(nested).toEqual([true]);

      // Out: the session's own tab, the file beside it as a top-level tab.
      await sw.click();
      await expect(page).toHaveURL(new RegExp(`/dock/shell/agentic_process-${fixture.processId}`));
      await expect(sw).toHaveAttribute('aria-label', 'Enter Vibe mode');
      await expect.poll(nested).toEqual([false]);

      // History can revisit the document, but only the switch can undo Exit.
      await page.goBack();
      await expect(page).not.toHaveURL(displayUrlRe(fixture.projectId, fixture.processId));
      // Back may resolve the file by entity ID: that tab takes the slot and the session-suffixed one is folded
      // behind it, so look for the document in either form.
      const documentTabs = async () =>
        (await listTabs(request)).filter(
          (row) => row.pointer?.includes(fixture.projectId) && row.pointer.includes('/editor/markdown/'),
        );
      await expect.poll(async () => (await documentTabs()).map((t) => !!t.parent_tab_id)).toEqual([false]);
      await page.locator(`[data-terminal-target="shell|agentic_process-${fixture.processId}"]`).click();
      await expect(sw).toHaveAttribute('data-vibe-mode', 'off');
      await sw.click();
      await expect(sw).toHaveAttribute('data-state', 'in');
      await expect.poll(nested).toEqual([true]);
      // Back may have resolved the file by entity ID while it was outside Vibe.
      // Re-entry must consume that alias, leaving only the session and its child.
      const rows = await listTabs(request);
      const documents = rows.filter(
        (row) => row.pointer?.includes(fixture.projectId) && row.pointer.includes('/editor/markdown/'),
      );
      expect(documents).toHaveLength(1);
      expect(displayChildren(rows, fixture.processId)).toEqual(documents);
    } finally {
      await destroyVibeFixture(request, fixture);
    }
  });

  test('VW-29: Chats and reload preserve an open document and its session', async ({ page, request }) => {
    const fixture = await seedLastVibeChat(request, page, 'vibe-chats');
    try {
      const doc = path.join(fixture.root, 'review.md');
      writeFileSync(doc, '# VW29_REVIEW\n', 'utf8');
      await showPath(request, fixture.processId, doc);
      await expect(page.getByText('VW29_REVIEW')).toBeVisible();
      const children = async () => displayChildren(await listTabs(request), fixture.processId).map((t) => t.id);
      await expect.poll(children).toHaveLength(1);
      const before = await children();
      await page.locator('[data-rail-item="chats"]').click();
      await expect(page.getByTestId('needs-you-menu')).toBeVisible();
      await page.reload();
      await page.locator(`[data-terminal-target="shell|agentic_process-${fixture.processId}"]`).click();
      await expect(page.getByText('VW29_REVIEW')).toBeVisible();
      await expect(page.locator('[data-testid="vibe-switch"]:visible')).toHaveAttribute('data-state', 'in');
      expect(await children()).toEqual(before);
    } finally {
      await destroyVibeFixture(request, fixture);
    }
  });

  test('VW-28: a tab on Vibe auto enters by itself on the first show, once', async ({ page, request }) => {
    const fixture = await createVibeFixture(request, 'vibe-auto');
    try {
      const first = path.join(fixture.root, 'vw28-first.md');
      const second = path.join(fixture.root, 'vw28-second.md');
      writeFileSync(first, '# VW28_FIRST\n', 'utf8');
      writeFileSync(second, '# VW28_SECOND\n', 'utf8');
      const sw = page.locator('[data-testid="vibe-switch"]:visible');
      const session = async () =>
        (await listTabs(request)).find((t) => t.target_type === 'agentic_process' && t.target_id === fixture.processId);
      const mode = async () => ((await session()) as { vibe_mode?: string } | undefined)?.vibe_mode;
      const topLevel = async () => (await listTabs(request)).filter((t) => !t.parent_tab_id).length;

      await page.goto(`/dock/shell/agentic_process-${fixture.processId}?viewMode=advanced`);
      await expect(sw).toHaveAttribute('data-vibe-mode', 'auto');
      await expect.poll(mode).toBe('auto');
      const before = await topLevel();

      // The first show: Vibe, the file inside it, no tab added to the strip.
      await showPath(request, fixture.processId, first);
      await expect(page.getByText('VW28_FIRST')).toBeVisible();
      await expect(sw).toHaveAttribute('data-state', 'in');
      await expect.poll(mode).toBe('on');
      expect(await topLevel()).toBe(before);

      // The user leaves: off. The next show opens beside, and the tab stays plain.
      await sw.click();
      await expect(sw).toHaveAttribute('data-vibe-mode', 'off');
      await expect.poll(mode).toBe('off');
      const out = await topLevel();
      await showPath(request, fixture.processId, second);
      await expect.poll(topLevel).toBe(out + 1);
      await expect(sw).toHaveAttribute('data-state', 'out');
      expect(await mode()).toBe('off');
    } finally {
      await destroyVibeFixture(request, fixture);
    }
  });
});
