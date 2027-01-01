/**
 * Browser scenario — chat with an agent's CLOUD placement through its `chat` endpoint.
 *
 * Precondition (seeded outside — a deploy is a real box, never a test's job): the
 * agent is deployed on a hub, and this desktop instance holds the placement
 * (`DAC_DEPLOYMENT_ID`) and its endpoints. Two surfaces, one endpoint:
 *
 *   1. DESKTOP (`DAC_FE_PORT`/`DAC_BE_PORT`): the agent profile, the cloud place's
 *      chat panel — the turn goes desktop → hub → box and its reply streams back;
 *      a reload shows the conversation as it stands.
 *   2. HUB UI (`DAC_HUB_FE_PORT`, a hub-mode dev UI proxying to its hub): the
 *      owner, signed in by the test through the hub's login API
 *      (`DAC_HUB_EMAIL`/`DAC_HUB_PASSWORD`, a seeded test user), selects the agent
 *      in the WorldView and chats with the same placement from the hub itself.
 *
 * The token in each prompt is what proves a model read it: an echo of the
 * question would carry it too, so the assistant's own message is matched.
 */
import { expect, type Page, test } from '@playwright/test';

const BE = `http://localhost:${process.env.DAC_BE_PORT || '6009'}`;
const HUB_FE = `http://localhost:${process.env.DAC_HUB_FE_PORT || '4098'}`;
const AGENT_ID = process.env.DAC_AGENT_ID?.trim() ?? '';
const DEPLOYMENT_ID = process.env.DAC_DEPLOYMENT_ID?.trim() ?? '';
/** The project the deployment places (its parent). */
const PROJECT_ID = process.env.DAC_PROJECT_ID?.trim() ?? '';
const HUB_EMAIL = process.env.DAC_HUB_EMAIL?.trim() ?? '';
const HUB_PASSWORD = process.env.DAC_HUB_PASSWORD ?? '';

async function getJson(url: string): Promise<any> {
  const r = await fetch(url, { signal: AbortSignal.timeout(20_000) });
  return r.json();
}

/** The deployment's page in its project, its main agent's chat open — a URL, like every dock state. */
const CHAT_PATH = `/dock/project/${PROJECT_ID}/project-deployments?deployment=${DEPLOYMENT_ID}&chat=${DEPLOYMENT_ID}`;

/** Send one token prompt in the open panel; the assistant's reply carries the token. */
async function chatOnce(page: Page): Promise<string> {
  const panel = page.getByTestId('deployed-agent-chat');
  await expect(panel).toBeVisible();
  const token = `PONG${Date.now().toString(36).toUpperCase()}`;
  const composer = panel.getByTestId('entity-execution-input');
  await expect(composer).toBeEnabled();
  await composer.fill(`Reply with exactly the word ${token} and nothing else.`);
  await composer.press('Enter');
  await expect(panel.getByTestId('deployed-agent-chat-user').filter({ hasText: token })).toBeVisible();
  await expect(panel.getByTestId('deployed-agent-chat-assistant').filter({ hasText: token })).toBeVisible();
  await expect(panel.getByTestId('deployed-agent-chat-error')).toHaveCount(0);
  return token;
}

test.describe('desktop', () => {
  test.beforeAll(async () => {
    if (!AGENT_ID || !DEPLOYMENT_ID) {
      test.skip(true, 'DAC_AGENT_ID and DAC_DEPLOYMENT_ID name an already-deployed agent — seed one first');
    }
    try {
      const h = await fetch(`${BE}/api/v1/health/status`, { signal: AbortSignal.timeout(2000) });
      if (!h.ok) throw new Error('unhealthy');
    } catch {
      test.skip(true, `backend not up on ${BE} — launch a disposable instance first`);
    }
    const bootstrap = await getJson(`${BE}/api/v1/graph/bootstrap`);
    expect(bootstrap?.data?.supported_pages, 'this must be the DESKTOP runtime').toContain('desk');
    const deployment = await getJson(`${BE}/api/v1/graph/deployment/${DEPLOYMENT_ID}`);
    expect(deployment?.data?.parent_type_id, 'the placement belongs to the project').toBe(`project-${PROJECT_ID}`);
    expect(deployment?.data?.main_agent_id, 'the agent answers on it').toBe(`agent-${AGENT_ID}`);
    expect(deployment?.data?.target?.provider, 'the placement is not on this machine').not.toBe('local');
  });

  test('the cloud place chat streams the agent reply through the hub, and a reload keeps it', async ({ page }) => {
    await page.goto(CHAT_PATH);
    const token = await chatOnce(page);
    await page.reload();
    const panel = page.getByTestId('deployed-agent-chat');
    await expect(panel.getByTestId('deployed-agent-chat-assistant').filter({ hasText: token })).toBeVisible();
  });
});

test.describe('hub UI', () => {
  test.beforeAll(async () => {
    if (!AGENT_ID || !DEPLOYMENT_ID || !HUB_EMAIL || !HUB_PASSWORD) {
      test.skip(true, 'DAC_HUB_EMAIL / DAC_HUB_PASSWORD name the seeded owner on the hub');
    }
    // Through the dev UI's own proxy: the runtime the browser will actually talk to.
    const bootstrap = await getJson(`${HUB_FE}/api/v1/graph/bootstrap`);
    expect(bootstrap?.data?.supported_pages, 'this must be the HUB runtime').toEqual(['hub']);
  });

  test('the owner chats with the placement from the hub itself', async ({ page }) => {
    // Signed in through the hub's login API — through the dev UI's proxy, so the
    // session cookie is the browser's for this origin.
    const login = await page.request.post(`${HUB_FE}/api/v1/login`, {
      data: { email: HUB_EMAIL, password: HUB_PASSWORD },
    });
    expect(login.ok(), 'the seeded owner signs in').toBe(true);
    // The deployment's page in its project's Deployments, the main agent's chat open by URL.
    await page.goto(
      `${HUB_FE}/dock/hub/project/${PROJECT_ID}/project-deployments?deployment=${DEPLOYMENT_ID}&chat=${DEPLOYMENT_ID}`,
    );
    await expect(page, 'the hub UI, not its login page').not.toHaveURL(/login\.html/);
    await chatOnce(page);
  });
});
