// How a task's recap looks and acts — the viewer for the `task.recap` kind
// (flow_sdk/schema/data_spec/task_recap_spec.py TaskRecapSpec): the summary, then one button per action.
// An action applies its parts in order — a message in the task's conversation, a new owner, a new
// status — through the routes every client uses (`ctx.act`). Hovering a button shows its parts; ✎ opens
// the same card editable, and Update runs the edited action.
//
// Self-contained: everything comes in through `ctx`, so this module imports nothing.
// Contract: ts_sdk/src/viewers/contract.ts.

export const contract = 1;

// The app's own words for them (ui/src/components/task-bar/constants.ts STATUS_LABELS).
const STATUS = { to_do: 'New', in_progress: 'In progress', waiting_reply: 'Waiting for reply', done: 'Done', canceled: 'Canceled' };
// The status route's words (flow_sdk/app/actions/help_task_status.py SETTABLE).
const ROUTE_STATUS = { to_do: 'open', waiting_reply: 'waiting', in_progress: 'in_progress', done: 'done', canceled: 'canceled' };

/** Who `id` is, by name when the recap knows it. */
const nameOf = (v, id) => (v.people || []).find((p) => p.id === id)?.display_name || id;

/** Apply `action` to the recap's task; the parts it changed, in words. */
async function apply(ctx, v, action) {
  const did = [];
  if (action.message && v.conversation) {
    await ctx.act(`/api/v1/graph/conversation/${v.conversation}/add_message`, { type: 'flow_message', text: action.message });
    did.push('said in the conversation');
  }
  if (action.assignee) {
    const to = action.assignee.includes('@') ? { email: action.assignee } : { user_id: action.assignee };
    await ctx.act(`/api/v1/graph/task/${v.task}/assign-task`, to);
    did.push(`assigned to ${nameOf(v, action.assignee)}`);
  }
  if (action.status) {
    await ctx.act('/api/v1/task-status', { status: ROUTE_STATUS[action.status], task_id: v.task });
    did.push(STATUS[action.status]);
  }
  return did;
}

// An action's parts: its field, its icon, and how it reads.
const PARTS = [
  ['message', '💬', (v, a) => a.message],
  ['assignee', '👤', (v, a) => nameOf(v, a.assignee)],
  ['status', '◐', (v, a) => STATUS[a.status] || a.status],
];

function parts(h, v, action) {
  return PARTS.filter(([field]) => action[field])
    .map(([, icon, text]) => h('div', { class: 'tr-part' }, h('span', { class: 'tr-icon' }, icon), h('span', {}, text(v, action))));
}

function select(h, options, value, testId) {
  return h('select', { class: 'tr-input', 'data-testid': testId },
    ...options.map(([v, label]) => h('option', { value: v, ...(v === (value || '') ? { selected: '' } : {}) }, label)));
}

/** The editable card: the action's parts, prefilled; Update hands back the edited action. */
function editor(h, v, action, onUpdate, onCancel) {
  const message = v.conversation
    ? h('textarea', { class: 'tr-input', rows: '3', 'data-testid': 'task-recap-edit-message' }, action.message || '')
    : null;
  const owner = select(h, [['', 'Owner stays'], ...(v.people || []).map((p) => [p.id, p.display_name || p.id])], action.assignee, 'task-recap-edit-owner');
  const status = select(h, [['', 'Status stays'], ...Object.entries(STATUS)], action.status, 'task-recap-edit-status');
  return h('div', { class: 'tr-card tr-edit', 'data-testid': 'task-recap-editor' },
    message ? h('label', { class: 'tr-field' }, h('span', {}, 'Message'), message) : null,
    h('label', { class: 'tr-field' }, h('span', {}, 'Owner'), owner),
    h('label', { class: 'tr-field' }, h('span', {}, 'Status'), status),
    h('div', { class: 'tr-row' },
      h('button', { class: 'tr-button tr-primary', type: 'button', 'data-testid': 'task-recap-update',
        onclick: () => onUpdate({ label: action.label, message: message?.value.trim() || null,
          assignee: owner.value || null, status: status.value || null }) }, 'Update'),
      h('button', { class: 'tr-button', type: 'button', onclick: onCancel }, 'Cancel')));
}

const single = {
  async mount(el, req, ctx) {
    const { h } = ctx;
    const mode = req.mode || 'view';
    if (mode === 'edit' || mode === 'compare') return ctx.generic.single.mount(el, req, ctx);
    const v = req.value || {};
    const summary = h('span', { class: 'tr-summary', 'data-testid': 'task-recap-summary' }, v.summary || '');
    el.replaceChildren();
    if (mode === 'line' || !ctx.act) {
      el.append(summary);
      return {};
    }
    const root = h('div', { class: 'tr-root', 'data-testid': 'task-recap' });
    const status = h('div', { class: 'tr-status', hidden: '' });

    const run = async (action) => {
      root.querySelectorAll('button').forEach((b) => { b.disabled = true; });
      status.hidden = false;
      status.className = 'tr-status';
      status.replaceChildren('Updating…');
      try {
        const did = await apply(ctx, v, action);
        const back = action.status && v.status && ROUTE_STATUS[v.status] && v.status !== action.status;
        const undo = back ? h('button', { class: 'tr-button', type: 'button', 'data-testid': 'task-recap-undo',
          onclick: async () => {
            undo.disabled = true;
            await ctx.act('/api/v1/task-status', { status: ROUTE_STATUS[v.status], task_id: v.task });
            status.replaceChildren(`Status back to ${STATUS[v.status] || v.status}. A message sent and a new owner stay.`);
          } }, 'Undo') : null;
        status.replaceChildren(h('span', { 'data-testid': 'task-recap-done' }, `Done: ${did.join(' · ')}`), ...(undo ? [undo] : []));
      } catch (e) {
        status.className = 'tr-status tr-failed';
        status.replaceChildren(`Could not update: ${e?.message ?? e}`);
        root.querySelectorAll('button').forEach((b) => { b.disabled = false; });
      }
    };

    const buttons = (v.actions || []).map((action) => {
      const card = h('div', { class: 'tr-card tr-hover', 'data-testid': 'task-recap-card' }, ...parts(h, v, action));
      const slot = h('span', { class: 'tr-slot' });
      const edit = h('button', { class: 'tr-button tr-pen', type: 'button', title: 'Edit before it runs',
        'data-testid': 'task-recap-edit',
        onclick: () => {
          if (slot.firstChild) return slot.replaceChildren();
          slot.replaceChildren(editor(h, v, action, (edited) => { slot.replaceChildren(); run(edited); }, () => slot.replaceChildren()));
        } }, '✎');
      return h('span', { class: 'tr-action' },
        h('span', { class: 'tr-group' },
          h('button', { class: 'tr-button', type: 'button', 'data-testid': 'task-recap-action', onclick: () => run(action) },
            action.label, h('span', { class: 'tr-icons' }, PARTS.filter(([field]) => action[field]).map(([, icon]) => icon).join(''))),
          edit),
        card, slot);
    });
    root.append(summary, ...(buttons.length ? [h('div', { class: 'tr-actions' }, ...buttons)] : []), status);
    el.append(root);
    return {};
  },
};

export const viewers = { 'task.recap': { single } };

export const styles = `
.tr-root { display: flex; flex-direction: column; gap: .4rem; font-size: 13px; overflow-wrap: anywhere; }
.tr-summary { color: hsl(var(--foreground)); }
.tr-actions { display: flex; flex-wrap: wrap; gap: .5rem; }
.tr-action { position: relative; display: inline-flex; flex-direction: column; }
.tr-group { display: inline-flex; }
.tr-button { display: inline-flex; gap: .35rem; align-items: center; padding: .15rem .6rem; border-radius: 6px; font-size: 12px;
  cursor: pointer; border: 1px solid hsl(var(--border)); background: transparent; color: hsl(var(--foreground)); }
.tr-button:hover:not(:disabled) { background: hsl(var(--accent)); }
.tr-button:disabled { opacity: .5; cursor: default; }
.tr-group .tr-button:first-child { border-top-right-radius: 0; border-bottom-right-radius: 0; }
.tr-pen { border-left: 0; border-top-left-radius: 0; border-bottom-left-radius: 0; padding: .15rem .4rem; }
.tr-primary { background: hsl(var(--primary)); color: hsl(var(--primary-foreground)); border-color: hsl(var(--primary)); }
.tr-primary:hover:not(:disabled) { background: hsl(var(--primary) / .9); }
.tr-icons { font-size: 11px; opacity: .8; }
.tr-card { display: flex; flex-direction: column; gap: .35rem; padding: .5rem .6rem; border-radius: 8px; width: 20rem;
  border: 1px solid hsl(var(--border)); background: hsl(var(--popover)); color: hsl(var(--popover-foreground));
  box-shadow: 0 4px 16px rgb(0 0 0 / .15); }
.tr-hover { position: absolute; top: calc(100% + 4px); left: 0; z-index: 30; display: none; }
.tr-group:hover + .tr-hover { display: flex; }
.tr-edit { margin-top: .35rem; }
.tr-part { display: flex; gap: .4rem; }
.tr-icon { flex: none; }
.tr-field { display: flex; flex-direction: column; gap: .15rem; font-size: 12px; color: hsl(var(--muted-foreground)); }
.tr-input { font: inherit; font-size: 13px; padding: .25rem .4rem; border-radius: 6px; color: hsl(var(--foreground));
  border: 1px solid hsl(var(--border)); background: hsl(var(--background)); }
.tr-row { display: flex; gap: .5rem; }
.tr-status { display: flex; gap: .5rem; align-items: center; font-size: 12px; color: hsl(var(--muted-foreground)); }
.tr-status[hidden] { display: none; }
.tr-failed { padding: .25rem .5rem; border-radius: 6px; color: hsl(var(--foreground));
  border: 1px solid rgb(239 68 68 / .6); background: rgb(239 68 68 / .1); }
`;
