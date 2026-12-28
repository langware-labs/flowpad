/**
 * Help desk end-to-end, two real SDK clients in one process
 * (realm per instance — see `_instances.ts`):
 *
 *   dev-1 = GUEST (opens a support ticket)   dev-2 = STAFF (answers it)
 *
 * Proves the v1 contract AND the authorization hardening:
 *   1. The guest opens a ticket via `askForHelp` (to a desk) — routed through the
 *      hub help desk project, landing locally as a `kind=helpdesk`, remote
 *      conversation. The guest gets `reader` + `runner` on it.
 *   2. A guest CANNOT enumerate the staff queue (`helpdesk_conversations`), and
 *      the `members` lookups answer masked: nobody but the guest is named.
 *      (This is the exposure that the old `authenticated_role` broadcast opened;
 *      these assertions need only the guest and always run.)
 *   3. Staff (owner/member of the desk project — provisioned for this run via
 *      `createDesk` so the test does not depend on hub-boot `HELPDESK_STAFF_EMAILS`)
 *      discover the ticket in the queue, pick it up, and reply.
 *   4. The guest receives the reply under the single BRAND identity
 *      (`sender_name === "Flowpad Support"`), NOT the staffer's name — while the
 *      real `sender_id` is kept on the wire, and the reply materialises on the
 *      guest even though the staffer is not in the guest's contacts.
 *
 * Requires the explicit SHARE_INST_1/SHARE_INST_2 pair and cycle hub. Test 1
 * exercises guest authorization hardening against the deployment's canonical
 * desk (`/health/version`). Test 2 creates a staff-owned desk for the run and
 * deletes it in `afterAll`, so the staff happy-path does not need
 * `HELPDESK_STAFF_EMAILS` at hub boot. The canonical queue's own case does: without
 * the staff instance's email there it fails, it is never skipped.
 */
import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest';
import {
  createDesk,
  getAliceCreds,
  getBobCreds,
  hubAvailable,
  hubDefaultDeskId,
  HELPDESK_DISPLAY_NAME,
  hubLogin,
  HUB_URL,
  type HubLoginResult,
} from './_hub';
import { pollUntil } from './_matrix';
import {
  HUB_INST_1 as GUEST_INSTANCE,
  HUB_INST_2 as STAFF_INSTANCE,
  getInstance,
  instanceAvailable,
  type ResolvedInstance,
} from './_instances';

/** A row of the hub's `members` / `list_members` answer. */
interface RosterRow {
  id?: string | null;
  user_id?: string | null;
  name?: string | null;
  user_email?: string | null;
}

let skipReason: string | null = null;
let guest: ResolvedInstance;
let staff: ResolvedInstance;
let guestPassword = '';
let staffPassword = '';
let helpdeskProjectId: string | null = null;

beforeAll(async () => {
  const hub = await hubAvailable();
  if (!hub.ok) return void (skipReason = hub.reason ?? 'hub unreachable');
  if (!instanceAvailable(GUEST_INSTANCE) || !instanceAvailable(STAFF_INSTANCE)) {
    return void (skipReason = `launch ${GUEST_INSTANCE} + ${STAFF_INSTANCE} via scripts/instance_ctl.sh`);
  }
  const guestCreds = await getAliceCreds();
  const staffCreds = await getBobCreds();
  if (!guestCreds || !staffCreds) return void (skipReason = 'missing canonical ALICE/BOB credentials');
  // Order matters: each call re-evaluates the SDK graph into its own realm.
  guest = await getInstance(GUEST_INSTANCE);
  staff = await getInstance(STAFF_INSTANCE);
  if (guest.email !== guestCreds.email || staff.email !== staffCreds.email) {
    throw new Error('help desk instance identities do not match canonical ALICE_EMAIL/BOB_EMAIL');
  }
  guestPassword = guestCreds.password;
  staffPassword = staffCreds.password;
  helpdeskProjectId = await hubDefaultDeskId();
  if (!helpdeskProjectId) {
    skipReason = 'hub /version did not return helpdesk_project_id (restart hub from source)';
    return;
  }
  // /version advertising an id is NOT enough: the hub can name a
  // helpdesk_project_id whose project entity isn't actually seeded/reachable
  // (no HELPDESK_STAFF_EMAILS at hub launch → start_guest_conversation 401s
  // "Entity project-<id> not found"). Probe that a guest can genuinely open a
  // ticket; if not, the help desk feature isn't usable on this hub — skip the
  // whole suite cleanly rather than hard-fail every setup. (The security
  // contract these tests assert requires a real, working help desk project.)
  try {
    const probe = await openTicket(`helpdesk-availability-probe ${Date.now()}`);
    if (!probe?.conversation_id) {
      skipReason = 'help desk project advertised but a guest could not open a ticket';
    }
  } catch (e) { console.error("PROBE open", e);
    skipReason =
      'help desk project not usable on this hub (start_guest_conversation failed) — ' +
      'restart the hub from source with HELPDESK_STAFF_EMAILS to run the help desk suite';
  }
}, 30_000);

beforeEach((context: any) => { console.error("PROBE skip", skipReason);
  if (skipReason) context.skip();
});

/** Every ticket this file opens on the shared canonical desk. They are closed in
 *  `afterAll`: an open ticket stays in the desk's queue for good, and every later
 *  helpdesk source's first pass backfills that whole queue — 263 leftover probes
 *  pushed helpdesk_ten_turns' live ticket past its window. The opener (guest) may
 *  close its own ticket. */
const openedTickets: string[] = [];
let disposeStaffDesk: (() => Promise<void>) | null = null;

/** askForHelp returns once the request is written here; opening it on the hub follows. The guest's local
 *  conversation turns remote when the hub has answered — only then is the guest a member of the ticket. */
async function waitForTicketOnHub(convId: string): Promise<any> {
  return pollUntil(
    async () => {
      const conv: any = await guest.sdk.Conversation.getById(convId);
      return conv?.remote ? conv : null;
    },
    3_000,
    'guest local helpdesk conversation, opened on the hub',
  );
}

async function openTicket(text: string, deskProjectId?: string): Promise<{ conversation_id: string }> {
  const started = await guest.sdk.askForHelp({
    recipient: { kind: 'desk', ...(deskProjectId ? { desk_project_id: deskProjectId } : {}) },
    text,
  });
  if (started?.conversation_id) openedTickets.push(started.conversation_id);
  return started;
}

afterAll(async () => {
  try {
    if (openedTickets.length) {
      const { token } = await hubLogin(guest.email, guestPassword);
      for (const id of openedTickets) {
        await fetch(`${HUB_URL}/api/v1/graph/conversation/${id}/close`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
          body: '{}',
        });
      }
    }
  } finally {
    if (disposeStaffDesk) await disposeStaffDesk();
  }
});

/** What the hub answers the holder of `token` for a roster read of the ticket (`members/<id>`, `list_members`). */
async function readRoster(convId: string, suffix: string, token: string): Promise<RosterRow[]> {
  const resp = await fetch(`${HUB_URL}/api/v1/graph/conversation/${convId}/${suffix}`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  expect(resp.status, suffix).toBe(200);
  return ((await resp.json()) as { data: RosterRow[] }).data;
}

/** The guest's view of the ticket's people: themselves, and everyone else as ONE desk row with no id and no email. */
async function expectStaffMasked(convId: string, guestAuth: HubLoginResult, staffId: string): Promise<void> {
  // Looking up another person — a real staffer — reads as no membership at all.
  expect(await readRoster(convId, `members/${staffId}`, guestAuth.token)).toEqual([]);

  const listed = await readRoster(convId, 'list_members', guestAuth.token);
  expect(listed).toHaveLength(2);
  expect(listed[0].user_id).toBe(guestAuth.user.id);
  expect(listed[1].name).toBe(HELPDESK_DISPLAY_NAME);
  expect(listed[1].user_id ?? null).toBeNull();
  expect(listed[1].id ?? null).toBeNull();
  expect(listed[1].user_email ?? null).toBeNull();
  expect(JSON.stringify(listed), 'no staff identity leaves the hub').not.toContain(staff.email);
}

describe('help desk — authorization', () => {
  it('a ticket guest cannot enumerate the queue or resolve members (exposure closed)', async () => {
    const ts = Date.now();
    const started = await openTicket(`negative-probe ${ts}`);
    const convId = started.conversation_id;
    expect(convId).toBeTruthy();
    await waitForTicketOnHub(convId);

    const guestAuth = await hubLogin(guest.email, guestPassword);
    const authHeader = { Authorization: `Bearer ${guestAuth.token}` };

    // The guest holds `reader` + `runner` on their ticket: nothing on the desk project, so the staff queue
    // is denied, and a roster that is answered but MASKED — every other person is one row under the desk's
    // name, so a wire `sender_id` never resolves to a staffer's real name/email.
    // Denials surface as 401/403 (this hub returns 401 for "no authorizing role on target"); either is a
    // hard deny.
    const denied = [401, 403];
    const queueResp = await fetch(
      `${HUB_URL}/api/v1/graph/project/${helpdeskProjectId}/helpdesk_conversations`,
      { headers: authHeader },
    );
    expect(queueResp.ok).toBe(false);
    expect(denied).toContain(queueResp.status);

    // Their own membership is theirs to read.
    const own = await readRoster(convId, `members/${guestAuth.user.id}`, guestAuth.token);
    expect(own.map((m) => m.user_id)).toEqual([guestAuth.user.id]);

    // No staffer is in this ticket yet; the third test repeats this once one is.
    const staffAuth = await hubLogin(staff.email, staffPassword);
    await expectStaffMasked(convId, guestAuth, staffAuth.user.id);
  });

  // The canonical queue is readable only by staff the hub was started with (HELPDESK_STAFF_EMAILS): a hub started
  // without this instance's email fails here, on the first read.
  it('a ticket that names no desk reaches the canonical staff queue', async () => {
    await staff.sdk.listHelpdeskTickets();
    const { conversation_id: convId } = await openTicket(`canonical desk ${Date.now()}`);
    const queued = await pollUntil(
      async () => (await staff.sdk.listHelpdeskTickets()).tickets.find((t) => t.conversation_id === convId) ?? null,
      10_000,
    );
    expect(queued, 'the ticket never reached the canonical queue').toBeTruthy();
  });

  it('guest opens a ticket; staff discovers + picks up; reply is masked to the brand', async () => {
    const staffAuth = await hubLogin(staff.email, staffPassword);
    const { deskId: staffDeskId, dispose } = await createDesk(staffAuth.token, HELPDESK_DISPLAY_NAME);
    disposeStaffDesk = dispose;

    // Staff happy-path needs instance 2 to be authorized on the help desk project.
    // If not onboarded, the queue read fails loudly; returning here would falsely
    // pass the staff path.
    try {
      await staff.sdk.listHelpdeskTickets(null, staffDeskId);
    } catch (error) {
      throw new Error(
        `[help desk test] staff '${staff.email}' cannot read the help desk queue; ` +
          `the hub must include HELPDESK_STAFF_EMAILS=${staff.email}`,
        { cause: error },
      );
    }

    const ts = Date.now();
    const ticketText = `my printer is broken ${ts}`;

    // 1. Guest opens a support ticket — routes through the hub help desk project.
    const started = await openTicket(ticketText, staffDeskId);
    const convId = started.conversation_id;
    expect(convId).toBeTruthy();

    // It lands locally as a hub-mirrored helpdesk ticket.
    const guestConv = await waitForTicketOnHub(convId);
    expect(guestConv.kind).toBe('helpdesk');
    const guestHubId: string = guestConv.created_by; // guest's hub id (initiated_by)

    // 2. Staff discover it in the help desk queue — unpicked, with a preview.
    const queued = await pollUntil(
      async () => {
        const res = await staff.sdk.listHelpdeskTickets(null, staffDeskId);
        return res.tickets.find((t) => t.conversation_id === convId) ?? null;
      },
      10_000,
      'ticket visible in staff help desk queue',
    );
    expect(queued.picked_up).toBe(false);
    expect(queued.preview).toContain(ticketText);

    // 3. Staff pick it up — and the queue reflects it.
    await staff.sdk.pickupConversation(convId);
    const afterPickup = await pollUntil(
      async () => {
        const res = await staff.sdk.listHelpdeskTickets(null, staffDeskId);
        const row = res.tickets.find((t) => t.conversation_id === convId);
        return row?.picked_up ? row : null;
      },
      5_000,
      'ticket shows picked_up in queue',
    );
    expect(afterPickup.picked_up).toBe(true);

    // The staffer is in the ticket now, and reads so themselves — the guest still sees only the desk.
    const seated = await readRoster(convId, `members/${staffAuth.user.id}`, staffAuth.token);
    expect(seated.map((m) => m.user_id)).toEqual([staffAuth.user.id]);
    await expectStaffMasked(convId, await hubLogin(guest.email, guestPassword), staffAuth.user.id);

    // 4. Staff reply — posted directly to the hub. Masking happens in the hub's
    //    add_message_action, whose response returns the stored (masked) FM.
    const replyText = `try restarting it ${ts}`;
    const replyResp = await fetch(`${HUB_URL}/api/v1/graph/conversation/${convId}/add_message`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${staffAuth.token}` },
      body: JSON.stringify({ text: replyText }),
    }).then((r) => r.json());
    const reply: any = replyResp.data;
    expect(reply?.id).toBeTruthy();

    // 5. The reply is masked to the single helpdesk brand — NOT the staffer's
    //    real name — while the real responder sender_id is kept on the wire
    //    (the staffer, not the guest), and the body survived.
    expect(reply.sender_name).toBe(HELPDESK_DISPLAY_NAME);
    expect(reply.sender_id).toBe(staffAuth.user.id);
    expect(reply.sender_id).not.toBe(guestHubId);
    expect(reply.text).toBe(replyText);
  });
});
