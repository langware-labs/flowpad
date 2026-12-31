/**
 * Share-over-conversation matrix — REAL UI on BOTH sides.
 *
 * Every scenario walks the four steps the product defines for any share:
 *   1. share    — sender performs the share through the real entry-point UI
 *   2. receive  — receiver synchronizes its immediate assignment
 *   3. open     — receiver opens the shared asset; it renders with a clean
 *                 console (manual_regression noise filter applied)
 *   4. reply    — receiver replies in the composer; sender sees it arrive
 *
 * Entry points: asset-page share (workflow — the MarkdownEditor share button
 * every md-backed editor inherits; chart — the AssetEditorHeader button)
 * and message forward. Assets are seeded via each instance's SDK realm; every
 * share/open/reply interaction is driven through the real browser (Playwright,
 * headless Chromium).
 *
 * All scenarios drive the full four-step loop. A/B step 3 (open the shared
 * asset) exercises the receiver body-bundle path: the matrix originally found
 * that shared workflow/chart entities never materialized on the receiver
 * (their bytes weren't packed, and their ids weren't carried) — now fixed in
 * `flow_message_bundle.py` (workflow/chart added to `_FS_ROOTED_TYPES` +
 * sender id injected into the main doc's frontmatter so the receiver
 * materializes the SAME entity). Forward (C) needs no body bundle.
 *
 * Note: scenarios share browser pages, so all-green-in-one-run can be timing
 * flaky on a busy host (each passes individually); per-`describe` contexts
 * would isolate them further.
 *
 * Requires the explicit SHARE_INST_1/SHARE_INST_2 pair with live frontends and
 * the cycle-owned FLOWPAD_HUB_URL. Skips when the hub or instances aren't up.
 */
import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest';
import type { Browser } from 'playwright';
import { testEntityName } from '../_cleanup';
import { hubAvailable } from './_hub';
import {
  HUB_INST_1 as INST_1,
  HUB_INST_2 as INST_2,
  getInstance,
  instanceAvailable,
  type ResolvedInstance,
} from './_instances';
import {
  driveShareDialog,
  launchBrowser,
  mapConversationToProject,
  openAssignedConversationInUI,
  openConversation,
  openInstancePage,
  realConsoleErrors,
  replyInComposer,
  resetConsoleErrors,
  waitForMessageText,
  type InstancePage,
} from './_browser';
import { adjusted } from '../adjustableTimeout';

let skipReason: string | null = null;
let dev1: ResolvedInstance;
let dev2: ResolvedInstance;
let browser: Browser;
let p1: InstancePage; // sender's window
let p2: InstancePage; // receiver's window

const ts = Date.now();
const ownedEntityNames = new Set<string>();
const ownedConversationTitles = new Set<string>();

/** Mint a unique label and retain this file's exact cleanup ownership. */
function ownedTestEntityName(kind: string): string {
  const name = testEntityName(kind);
  ownedEntityNames.add(name);
  if (kind === 'conv') ownedConversationTitles.add(name);
  return name;
}

beforeAll(async () => {
  const hub = await hubAvailable();
  if (!hub.ok) return void (skipReason = hub.reason ?? 'hub unreachable');
  if (!instanceAvailable(INST_1) || !instanceAvailable(INST_2)) {
    return void (skipReason = `launch ${INST_1} + ${INST_2} via scripts/instance_ctl.sh`);
  }
  dev1 = await getInstance(INST_1);
  dev2 = await getInstance(INST_2);
  browser = await launchBrowser();
  p1 = await openInstancePage(browser, INST_1);
  p2 = await openInstancePage(browser, INST_2);

  // Warm the editor routes once: the Vite dev server cold-transforms the
  // Milkdown/Monaco/Excalidraw bundles on first hit, which would otherwise
  // eat A1/B1's 30s budget. This is fixture warming, not a timeout bump.
  // These fixtures live across several `it` blocks. Do not register them with
  // the generic afterEach cleanup; this file's two-realm afterAll owns them.
  const warm = await dev1.sdk.DynamicWorkflow.createInProject(null, ownedTestEntityName('workflow'));
  await p1.page.goto(
    `${p1.feUrl}/dock/assets/editor/dynamic_workflow/typeid/dynamic_workflow-${warm.id}?viewMode=advanced`,
    {
      waitUntil: 'domcontentloaded',
    },
  );
  const warmShare = p1.page.getByTestId('entity-actions-share');
  await warmShare.waitFor({ timeout: adjusted(60_000) }).catch(() => undefined);
  // Open + close the share dialog once too: its chunk, the contact picker,
  // and the conversations-for-contacts query all cold-load on first open.
  if (await warmShare.isVisible().catch(() => false)) {
    await warmShare.click().catch(() => undefined);
    await p1.page
      .getByTestId('share-to-conversation-dialog')
      .waitFor({ timeout: adjusted(30_000) })
      .catch(() => undefined);
    await p1.page.keyboard.press('Escape');
    await p1.page.waitForTimeout(500);
  }

  // Warm the RECEIVER's (p2) editor bundles too — p2 is a SEPARATE Vite dev
  // server, so the first editor open (A3) would otherwise cold-transform the
  // Milkdown/Excalidraw bundles. Route to each editor once to trigger it.
  const warmWf2 = await dev2.sdk.DynamicWorkflow.createInProject(null, ownedTestEntityName('workflow'));
  await p2.page.goto(
    `${p2.feUrl}/dock/assets/editor/dynamic_workflow/typeid/dynamic_workflow-${warmWf2.id}?viewMode=advanced`,
    {
      waitUntil: 'domcontentloaded',
    },
  );
  await p2.page
    .locator('[data-testid="dynamic-workflow-editor"]')
    .waitFor({ timeout: adjusted(60_000) })
    .catch(() => undefined);
  const warmWb2 = await dev2.sdk.Chart.create(ownedTestEntityName('chart'), 'excalidraw');
  const warmWbRef = (warmWb2 as { asset_ref?: string }).asset_ref;
  if (warmWbRef) {
    const { promises: nodeFs } = await import('node:fs');
    await nodeFs.mkdir(warmWbRef, { recursive: true });
    await nodeFs.writeFile(
      `${warmWbRef}/board.json`,
      JSON.stringify({ kind: 'excalidraw', version: 1, data: { elements: [] } }),
    );
    await nodeFs.writeFile(`${warmWbRef}/CHART.md`, '# warm chart\n');
  }
  await p2.page.goto(`${p2.feUrl}/dock/assets/editor/chart/typeid/chart-${warmWb2.id}?viewMode=advanced`, {
    waitUntil: 'domcontentloaded',
  });
  await p2.page
    .locator('[data-testid="chart-excalidraw"]')
    .waitFor({ timeout: adjusted(60_000) })
    .catch(() => undefined);
}, adjusted(120_000));

afterAll(async () => {
  await browser?.close();
  // This matrix materializes entities on BOTH instances (Alice creates + shares;
  // Bob receives copies). The global single-realm leak sweep can't reach the
  // far side. Conversations must go through their canonical cloud lifecycle:
  // deleting only the local mirrors makes the next conversation-list sync
  // rebuild every old hub conversation and starts a refetch/broadcast storm.
  if (!skipReason && dev1 && dev2) {
    const cleanupFailures: string[] = [];
    const instances = [dev1, dev2];
    const testConversations = new Map<ResolvedInstance, any[]>();

    // The forward scenario can create a Bob-owned conversation that is also
    // mirrored on Alice. Both mirrors omit created_by in the local hub
    // projection, so let the hub's owner check identify which side may delete.
    // Read local mirrors only: a teardown-time conversation-list action would
    // broad-sync unrelated historical hub conversations.
    for (const inst of instances) {
      const listed = await fetch(`${inst.apiUrl}/api/v1/graph/conversation`)
        .then((r) => r.json())
        .catch(() => null);
      const rows = ((listed?.data ?? []) as any[]).filter(
        (row) => row?.id && ownedConversationTitles.has(String(row?.title ?? '')),
      );
      testConversations.set(inst, rows);
    }

    for (const inst of instances) {
      for (const conversation of testConversations.get(inst) ?? []) {
        const id = String(conversation.id);
        let mode = conversation.remote ? 'delete_for_all' : 'local';
        // The same remote entity may already have disappeared after its owner
        // deleted it from the other instance. The action treats that missing
        // hub target as success and removes the remaining local mirror.
        let result = await fetch(`${inst.apiUrl}/api/v1/graph/conversation/${id}/delete`, { method: 'DELETE' })
          .then((r) => r.json())
          .catch(() => null);
        if (conversation.remote && result?.status !== 'SUCCESS' && Number(result?.data?.hub_status) === 403) {
          mode = 'leave';
          result = await fetch(`${inst.apiUrl}/api/v1/graph/conversation/${id}/leave`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: '{}',
          })
            .then((r) => r.json())
            .catch(() => null);
        }
        // Already gone (its owner's delete for everyone reached this box first): nothing to clean.
        const message = String(result?.message ?? '');
        const gone = message.includes('Conversation not found') || message.includes(`Entity not found: conversation/${id}`);
        if (result?.status !== 'SUCCESS' && !gone) {
          cleanupFailures.push(`${inst.name} conversation ${id} (${mode}): ${JSON.stringify(result)}`);
        }
      }
    }

    const SWEEP = ['skill', 'agent', 'workflow', 'dynamic_workflow', 'chart', 'markdown', 'spec', 'prompt'];
    for (const inst of [dev1, dev2]) {
      for (const type of SWEEP) {
        const list = await fetch(`${inst.apiUrl}/api/v1/graph/${type}`)
          .then((r) => r.json())
          .catch(() => null);
        for (const r of (list?.data ?? []) as any[]) {
          const label = String(r?.title ?? r?.name ?? '');
          if (ownedEntityNames.has(label) && r?.id) {
            // Folder/file-backed assets need the fs-records lifecycle so the
            // entity row, search index, and record directory disappear
            // together. Graph DELETE is retained only as a fallback for
            // entity-only types that do not have a registered record class.
            const recordDelete = await fetch(
              `${inst.apiUrl}/api/v1/graph/compute_node/@local/fs-records/${type}/${r.id}`,
              { method: 'DELETE' },
            ).catch(() => null);
            if (!recordDelete?.ok) {
              const graphDelete = await fetch(`${inst.apiUrl}/api/v1/graph/${type}/${r.id}`, {
                method: 'DELETE',
              }).catch(() => null);
              if (!graphDelete?.ok) {
                cleanupFailures.push(`${inst.name} ${type} ${r.id}: full purge and graph fallback failed`);
              }
            }
          }
        }
      }
    }
    if (cleanupFailures.length) {
      throw new Error(`share matrix cleanup failed:\n${cleanupFailures.join('\n')}`);
    }
  }
});

beforeEach((context: any) => {
  if (skipReason) context.skip();
});

/** Resolve a just-created conversation by its (unique, ts-stamped) title via
 *  the sender's backend — host-independent, so it works whether or not the
 *  share dialog's success screen survived the host re-render. */
async function conversationIdByTitle(inst: ResolvedInstance, title: string): Promise<string> {
  const deadline = Date.now() + adjusted(20_000);
  for (;;) {
    const rows = (await inst.sdk.Conversation.query(
      new inst.sdk.QueryRequest({
        type: 'conversation',
        query: { title },
        name: 'conversation by exact title (hub test)',
      }),
      true,
    ).catch(() => [])) as Array<{ id: string; title?: string }>;
    const hit = rows.find((c) => c.title === title);
    if (hit) {
      // The dialog can create the local Conversation before its FlowMessage
      // reaches the hub. Accepting in that gap joins a conversation whose hub
      // message list is still empty, so the receiver has nothing to render.
      // Stay inside this helper's existing deadline and require the newest
      // message to have crossed the hub boundary (created → sent or later).
      const pointers = ((hit as any).conversationMessageIds ?? []) as Array<{ id?: string }>;
      const latestId = pointers[pointers.length - 1]?.id;
      const latest = latestId ? await inst.sdk.FlowMessage.getById(latestId).catch(() => null) : null;
      if (latest && latest.delivery_status !== 'created') return hit.id;
    }
    if (Date.now() > deadline) throw new Error(`no conversation titled "${title}" on ${inst.name}`);
    await new Promise((res) => setTimeout(res, 500));
  }
}

/** Receiver-side: pull the body bundle (when the message carries one) and
 *  open the shared asset via its chip; assert the console stays clean. */
async function downloadAndOpenAssetClean(
  inst: InstancePage,
  conversationId: string,
  chipTestId: string,
  editorReadySelector: string,
): Promise<void> {
  await openConversation(inst, conversationId);
  // Map a fresh empty project FIRST — the asset copies there and the shared-asset
  // chip opens that project's view; an empty project keeps the open fast.
  await mapConversationToProject(inst, conversationId);
  const download = inst.page.getByTestId('download-attachments-button');
  // Sender uploads the body in the background — wait out UPLOADING, then click
  // Download. The chip flips from disabled ("not found locally") to enabled the
  // instant the receive path's CREATE data_op lands (no reload) — that's the
  // _notify_received_assets fix; without it the chip stays disabled forever.
  const deadline = Date.now() + adjusted(22_000);
  for (;;) {
    if (
      await inst.page
        .getByTestId(chipTestId)
        .first()
        .isVisible()
        .catch(() => false)
    )
      break;
    const visible = await download
      .first()
      .isVisible()
      .catch(() => false);
    if (
      visible &&
      (await download
        .first()
        .isEnabled()
        .catch(() => false))
    ) {
      await download
        .first()
        .click()
        .catch(() => undefined);
    }
    if (Date.now() > deadline) throw new Error(`chip ${chipTestId} never appeared on ${inst.name}`);
    await inst.page.waitForTimeout(400);
  }

  // STAGED RECEPTION (f1276cd5): download STAGES the asset (MessageAttachment,
  // scope=null) — the chip renders dashed and opens the review/install modal,
  // never the editor (consent boundary). Install explicitly into the mapped
  // project via the backend action, then open through the real chip. Installed,
  // it navigates straight to the entity: the review → Open detour is behind the
  // developer switch now (bd2e5b0d1 — a tab's `?viewMode=advanced` no longer
  // turns Advanced on). The chip owns the URL-first openDock action; a hard
  // page.goto here would tear down the live socket/watch graph, rerun
  // bootstrap, and make unrelated project indexing contend with the open.
  const chipMatch = /^entity-chip-([a-z_]+)-(.+)$/.exec(chipTestId);
  if (!chipMatch) throw new Error(`unexpected chip testid ${chipTestId}`);
  const [, assetType, assetId] = chipMatch;
  const convRow = await fetch(`${inst.apiUrl}/api/v1/graph/conversation/${conversationId}`)
    .then((r) => r.json())
    .catch(() => null);
  const projectId = convRow?.data?.project_id as string;
  let staged: any = null;
  const stagedDeadline = Date.now() + adjusted(10_000);
  while (!staged && Date.now() < stagedDeadline) {
    const rows = await fetch(`${inst.apiUrl}/api/v1/graph/message_attachment`)
      .then((r) => r.json())
      .catch(() => null);
    staged =
      ((rows?.data ?? []) as any[]).find((m) => m.conversation_id === conversationId && m.asset_id === assetId) ?? null;
    if (!staged) await inst.page.waitForTimeout(400);
  }
  if (!staged) throw new Error(`staged MessageAttachment for ${assetType}-${assetId} never appeared on ${inst.name}`);
  const install = await fetch(`${inst.apiUrl}/api/v1/graph/message_attachment/${staged.id}/install`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ scope: 'project', project_id: projectId }),
  }).then((r) => r.json());
  if (install?.status !== 'SUCCESS') {
    throw new Error(`install failed on ${inst.name}: ${JSON.stringify(install?.message)}`);
  }

  resetConsoleErrors(inst);
  // The install answers before the entity reaches the page; until then a click opens the review, not the editor.
  await inst.page.locator(`[data-testid="${chipTestId}"][data-state="installed"]`).first().waitFor();
  await inst.page.getByTestId(chipTestId).first().click();
  // Assert the editor CONTAINER attaches (it mounts when the asset resolves) +
  // a clean console — NOT a late toolbar button or strict dock-tab visibility,
  // which lag the actual open by tens of seconds in the dock split view.
  await inst.page.locator(editorReadySelector).first().waitFor({ state: 'attached', timeout: adjusted(15_000) });
  // Give late async errors a beat to surface before asserting.
  await inst.page.waitForTimeout(1_000);
  expect(realConsoleErrors(inst.consoleErrors)).toEqual([]);
}

// ─── Scenario A: asset-page share — dynamic workflow ────────────────────────
// DynamicWorkflow (not skill): it has a default_body_fn, so a bare SDK create
// materializes the .js and the editor mounts fully. (A skill create writes
// only the DB row — the editor sits on its missing-file card, which has no
// share affordance. That's the product's current shape, not a test gap.)

describe('A. asset-page share: workflow', () => {
  let workflowId: string;
  let convId: string;
  const replyText = `wf-reply-${ts}`;

  const convTitle = ownedTestEntityName('conv');

  it('A1 share — dev-1 shares from the workflow editor UI', async () => {
    const wf = await dev1.sdk.DynamicWorkflow.createInProject(null, ownedTestEntityName('workflow'));
    workflowId = wf.id!;
    await p1.page.goto(
      `${p1.feUrl}/dock/assets/editor/dynamic_workflow/typeid/dynamic_workflow-${workflowId}?viewMode=advanced`,
      {
        waitUntil: 'domcontentloaded',
      },
    );
    await p1.page.getByTestId('entity-actions-share').click({ timeout: adjusted(20_000) });
    await driveShareDialog(p1.page, {
      recipientEmail: dev2.email,
      note: `here is a workflow ${ts}`,
      title: convTitle,
    });
    convId = await conversationIdByTitle(dev1, convTitle);
    expect(convId).toBeTruthy();
  });

  it('A2 receive — dev-2 opens its assigned conversation', async () => {
    await openAssignedConversationInUI(p2, convId);
  });

  // Receiver materialization: the body bundle downloads, unpacks, and
  // materializes the shared workflow under the SAME id (the packer now adds
  // workflow/chart to `_FS_ROOTED_TYPES` and injects the sender id into
  // the asset's main doc — see flow_message_bundle.py). The chip then resolves
  // and opens the editor with a clean console.
  it('A3 open — dev-2 opens the shared workflow with a clean console', async () => {
    await downloadAndOpenAssetClean(
      p2,
      convId,
      `entity-chip-dynamic_workflow-${workflowId}`,
      '[data-testid="dynamic-workflow-editor"]',
    );
  });

  it('A4 reply — dev-2 replies; dev-1 sees it arrive', async () => {
    await openConversation(p2, convId);
    await mapConversationToProject(p2, convId); // composer send is project-gated
    await replyInComposer(p2, replyText);
    await openConversation(p1, convId);
    await waitForMessageText(p1, replyText);
  });
});

// ─── Scenario B: asset-page share — chart (AssetEditorHeader button) ────

describe('B. asset-page share: chart', () => {
  let wbId: string;
  let convId: string;
  const replyText = `wb-reply-${ts}`;
  const wbName = ownedTestEntityName('chart');
  const convTitle = ownedTestEntityName('conv');

  it('B1 share — dev-1 shares from the chart editor UI', async () => {
    const wb = await dev1.sdk.Chart.create(wbName, 'excalidraw');
    wbId = wb.id!;
    // Chart files materialize lazily on first editor persist; a fresh
    // entity has an empty folder and the board.json read never settles. Seed
    // the minimal board files the way the editor's first save would (the
    // instances run on this host, and asset_ref is a real local path).
    const assetRef = (wb as { asset_ref?: string }).asset_ref;
    if (assetRef) {
      const { promises: nodeFs } = await import('node:fs');
      await nodeFs.mkdir(assetRef, { recursive: true });
      await nodeFs.writeFile(
        `${assetRef}/board.json`,
        JSON.stringify({ kind: 'excalidraw', version: 1, data: { elements: [] } }),
      );
      await nodeFs.writeFile(`${assetRef}/CHART.md`, `# ${wbName}\n`);
    }
    await p1.page.goto(`${p1.feUrl}/dock/assets/editor/chart/typeid/chart-${wbId}?viewMode=advanced`, {
      waitUntil: 'domcontentloaded',
    });
    // Wait for the editor to finish mounting (board.json read settles) before
    // the share click — clicking mid-mount is what intermittently dropped the
    // share dispatch.
    await p1.page.getByTestId('chart-excalidraw').waitFor({ timeout: adjusted(25_000) });
    await p1.page.getByTestId('entity-actions-share').click({ timeout: adjusted(25_000) });
    await driveShareDialog(p1.page, {
      recipientEmail: dev2.email,
      note: `here is a chart ${ts}`,
      title: convTitle,
    });
    convId = await conversationIdByTitle(dev1, convTitle);
    expect(convId).toBeTruthy();
  });

  it('B2 receive — dev-2 opens its assigned conversation', async () => {
    await openAssignedConversationInUI(p2, convId);
  });

  // Receiver materializes the shared chart under the same id (see A3) —
  // its folder rides the bundle and the id is injected into CHART.md.
  it('B3 open — dev-2 opens the shared chart with a clean console', async () => {
    await downloadAndOpenAssetClean(p2, convId, `entity-chip-chart-${wbId}`, '[data-testid="chart-excalidraw"]');
  });

  it('B4 reply — dev-2 replies; dev-1 sees it arrive', async () => {
    await openConversation(p2, convId);
    await mapConversationToProject(p2, convId); // composer send is project-gated
    await replyInComposer(p2, replyText);
    await openConversation(p1, convId);
    await waitForMessageText(p1, replyText);
  });
});

// ─── Scenario C: forward a message into a new conversation ──────────────────

describe('C. forward a message', () => {
  let srcConvId: string;
  let fwdConvId: string;
  const fwdDstTitle = ownedTestEntityName('conv');

  it('C1 seed — dev-1 has a conversation with a sent message', async () => {
    // Seed a LOCAL source conversation with a text message via the SDK (the
    // entry point under test is the FORWARD UI, not this send). Only the
    // dialog-created destination belongs to this scenario's cloud contract;
    // sharing both sides creates an unrelated invitation/watch/sync lifecycle
    // that competes with the forward write.
    const conv = new dev1.sdk.Conversation({ title: ownedTestEntityName('conv') });
    await conv.save();
    const r = await fetch(`${dev1.apiUrl}/api/v1/graph/conversation/${conv.id}/add_message`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ message: `forward me ${ts}` }),
    }).then((x) => x.json());
    expect(r.data?.flow_message_id).toBeTruthy();
    srcConvId = conv.id!;
  });

  it('C2 forward — dev-1 forwards the message via the bubble UI', async () => {
    await openConversation(p1, srcConvId);
    await waitForMessageText(p1, `forward me ${ts}`);
    // Forward is a labelled action on the bubble itself (the ⋮ menu has no copy of it).
    await p1.page.getByTestId('message-forward').first().click({ timeout: adjusted(15_000) });
    await driveShareDialog(p1.page, {
      recipientEmail: dev2.email,
      title: fwdDstTitle,
    });
    fwdConvId = await conversationIdByTitle(dev1, fwdDstTitle);
    expect(fwdConvId).not.toBe(srcConvId);
  });

  it('C3 provenance — the clone renders the forwarded marker on dev-1', async () => {
    await openConversation(p1, fwdConvId);
    await waitForMessageText(p1, `forward me ${ts}`);
    // The forwarded note heads the clone's ⋮ menu.
    await p1.page.getByTestId('message-actions-menu').first().click({ timeout: adjusted(15_000) });
    await p1.page.getByTestId('message-forwarded-marker').waitFor({ timeout: adjusted(15_000) });
  });

  it('C4 receive — dev-2 opens the assignment and sees the forwarded text', async () => {
    await openAssignedConversationInUI(p2, fwdConvId);
    await openConversation(p2, fwdConvId);
    await waitForMessageText(p2, `forward me ${ts}`);
  });
});
