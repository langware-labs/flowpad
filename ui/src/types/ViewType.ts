import type * as lucideExports from 'lucide-react';
import type { LucideIcon } from 'lucide-react';
import { i18n } from '@lingui/core';
import { msg } from '@lingui/core/macro';
import type { MessageDescriptor } from '@lingui/core';
import { DOCK_KEYWORD, ViewType } from '@sdk';

/**
 * Re-export ViewType from SDK for convenience
 */
export { ViewType };

/**
 * Hardcoded dock keyword - appears in URL as /dock/...
 * Not flexible by design for security, validation, and clarity
 */
export { DOCK_KEYWORD };

/**
 * Valid view slots that can appear in URLs
 * Extensible - add new slots here as needed
 */
export const VIEW_SLOTS = {
  TAB: 'tab',
  ACTIVE_VIEW: 'activeView',
} as const;

/**
 * Type alias for view slot values
 */
export type ViewSlot = (typeof VIEW_SLOTS)[keyof typeof VIEW_SLOTS];
/**
 * Type alias for view type string values
 */
export type ViewTypeValue = `${ViewType}`;

/**
 * Viewer metadata registry
 * Single source of truth for all viewer information
 */
/** Every `lucide-react` export that is an icon component — what `lucideByName` can resolve. */
type LucideExportName = {
  [K in keyof typeof lucideExports]: (typeof lucideExports)[K] extends LucideIcon ? K : never;
}[keyof typeof lucideExports];

export interface ViewerMeta {
  title: MessageDescriptor;
  /** A view whose pointer selects between screens with different names (the endpoints view: LLM or
   *  Cloud APIs) says what differs for the one a pointer shows. Read through `viewerTitle` / `viewerIconName`. */
  screenFor?: (pointer: string) => Partial<Pick<ViewerMeta, 'title' | 'iconName'>> | undefined;
  /**
   * Icon component name (a string, to keep JSX out of this shared module).
   *
   * Derived from `lucide-react`'s own export map rather than hand-listed. The
   * hand-maintained 40-name allowlist that used to sit here had drifted from
   * the table it constrains — `Building2`, `Hash`, `RadioTower` and
   * `LayoutGrid` were all in use below and all missing from it, 7 errors —
   * and every icon added since would have drifted the same way. `lucideByName`
   * resolves these against exactly this namespace, so this is the real
   * constraint, it still catches a typo, and it cannot go stale.
   *
   * A glyph of our own pack is named by its tag (`flowpad.context`), which the
   * same resolver draws.
   *
   * The NAMESPACE, not lucide's `icons` map: the map has dropped the
   * deprecated aliases (`Home`, `FileQuestion`, `CheckSquare`, `SearchIcon`),
   * which the namespace still exports and `lucideByName` still resolves. The
   * map would have flagged four working icons as typos.
   */
  iconName: LucideExportName | `flowpad.${string}`;
  /** Where this viewer renders: 'overview' tab or dedicated tab */
  tabLocation: 'overview' | 'dedicated';
  /** Can this viewer be manually added as a tab? */
  canAddAsTab: boolean;
  /**
   * How the content panel frames this surface: `'fullbleed'` takes over the whole
   * panel (no tab strip) — a landing like Home; `'workspace'` (default when
   * omitted) renders inside the tabbed workspace (strip + body). This is the one
   * "is the strip shown?" bit, separate from `DockPointer.tabHash` ("is this a chip?").
   */
  chrome?: 'fullbleed' | 'workspace';
  /**
   * How a win/ focus window frames this viewer alone: `'bare'` (default) is the
   * view and nothing else; `'browser'` keeps the top nav bar and the footer.
   */
  focusChrome?: 'bare' | 'browser';
  /**
   * Who draws the phone header (below `md`): `'shell'` (default) is the shell's
   * `PhoneTopBar` — back · title · menu; `'own'` is the view itself, which then
   * carries a `PhoneMenuButton` in its own header.
   */
  phoneHeader?: 'shell' | 'own';
  /**
   * When true, every sub-pointer of this viewType folds into ONE tab — the
   * pointer is dropped from tab identity (`DockPointer.tabHash`/`toJSON`). Use for
   * views whose pointer is in-view sub-navigation (category/field) rather than a
   * distinct entity, e.g. Preferences' category tabs. (Scope-keyed views fold
   * too, but into one tab PER SCOPE — see `scopeKeyed`.)
   */
  foldsPointer?: boolean;
  /**
   * When true, tab identity is the SCOPE FILTER (one tab per project/user/global
   * scope), not the sub-pointer: `tabHash` becomes `<viewType>|<scopeKey>` and
   * `toJSON` persists the scope options so reopen restores it. Use for scoped
   * browsers (Assets, Explorer) where in-tab navigation must stay in one chip.
   */
  scopeKeyed?: boolean;
  /**
   * When true, tab identity is the FIRST pointer segment — the HOST — and every
   * deeper segment is sub-state *within* that host (a selected message inside a
   * conversation, a route inside an app). One tab per host, however deep the URL
   * goes. The third fold: `foldsPointer` above is one tab per VIEW, `scopeKeyed`
   * one per SCOPE, this one per HOST.
   *
   * ONLY when segment 0 is an ENTITY IDENTITY. NOT for a view whose first segment
   * is a DISCRIMINATOR — `lens` (`<category>/<type>/<ref>`), `k-browser`
   * (`vfs|typeid/<value>`), `graph` (`<type>/<id>`) — where folding would merge
   * every claude lens, or the entire knowledge browser, into one chip. The
   * failure is silent (tabs merge, nothing errors), so check this before setting
   * the flag on a new view.
   *
   * Prefer OPTIONS for new sub-state (`forStreamInbox` puts `conversation`/`message`
   * there, and options are excluded from `tabHash` for free). Use this flag when
   * the sub-state is already a documented, deep-linkable PATH that cannot move
   * without breaking existing links.
   */
  foldsSubPointer?: boolean;
  /**
   * When true, this view follows its data by itself and holds edits in progress, so beside a Vibe chat it is not
   * rebuilt when the agent's turn ends (`contentEpoch`, content-panel.tsx).
   */
  updatesItself?: boolean;
  /**
   * When true, this view is a HOST tab: it draws its own nested strip of child
   * tabs (`Tab.parent_tab_id` = this tab's id), one level deep — a host is never
   * a child. Which docks a host accepts as children lives in
   * `navigation/tab-hosts.ts` (mirrored by `_HOST_CHILD_RULES` in
   * `flow_sdk/builtin/tab.py`). Vibe is the first host.
   */
  hostsTabs?: boolean;
}

export const VIEWER_REGISTRY: Partial<Record<ViewType, ViewerMeta>> = {
  [ViewType.HOME]: {
    title: msg`Home`,
    iconName: 'Home',
    tabLocation: 'dedicated',
    canAddAsTab: true,
    chrome: 'fullbleed',
  },
  // Hub entity list by type (page=hub). Standard workspace chrome; the pointer
  // (the OSS entity type) selects which list, so it stays part of tab identity.
  [ViewType.HUB_RECORDS]: {
    title: msg`Records`,
    iconName: 'ListChecks',
    tabLocation: 'dedicated',
    canAddAsTab: true,
  },
  // Hub single-entity viewer (page=hub). Pointer = `<type>/<id>`.
  [ViewType.HUB_ENTITY]: {
    title: msg`Entity`,
    iconName: 'FileText',
    tabLocation: 'dedicated',
    canAddAsTab: true,
  },
  [ViewType.SYSTEM_PROFILE]: {
    title: msg`System Profile`,
    iconName: 'Activity',
    tabLocation: 'dedicated',
    canAddAsTab: true,
  },
  // ANALYSIS / CHAT / REASONING / UNSUPPORTED deliberately have NO row. A registry
  // row is what makes a view addressable (see `addressable` in the Python
  // ViewMeta), and none of these four has a case in the content panel — a dock URL
  // naming one falls through to `default: <HomeLanding/>`. They kept their rows for
  // years, so `flow schema views` advertised them and `flow show view chat` returned
  // exit 0 while showing the user Home. Retiring the row is what makes the catalogue
  // honest; the enum members stay, because old URLs must keep decoding.
  [ViewType.SHELL]: {
    title: msg`Worker`,
    iconName: 'Terminal',
    tabLocation: 'overview',
    canAddAsTab: true,
  },
  [ViewType.EDITOR]: {
    title: msg`Code Editor`,
    iconName: 'Code',
    tabLocation: 'overview',
    canAddAsTab: true,
  },
  [ViewType.WEB_APP]: {
    title: msg`Web App`,
    iconName: 'Globe',
    tabLocation: 'overview',
    canAddAsTab: true,
    focusChrome: 'browser',
  },
  [ViewType.APP]: {
    title: msg`App`,
    iconName: 'Globe',
    tabLocation: 'overview',
    // Not manually openable: an app is reached by showing/running one, never by
    // picking "App" from a menu — its pointer is a specific artifact.
    canAddAsTab: false,
  },
  [ViewType.DIFF]: {
    title: msg`Diff Viewer`,
    iconName: 'GitCompare',
    tabLocation: 'overview',
    canAddAsTab: false, // Only opened via checkpoint clicks, not manually
  },
  [ViewType.ARTIFACTS]: {
    title: msg`Artifacts`,
    iconName: 'ListCheck',
    tabLocation: 'dedicated',
    canAddAsTab: true,
  },
  [ViewType.MARKDOWN]: {
    title: msg`Markdown`,
    iconName: 'FileText',
    tabLocation: 'overview',
    canAddAsTab: false,
  },
  [ViewType.DOCS]: {
    title: msg`Docs`,
    iconName: 'BookOpen',
    tabLocation: 'dedicated',
    canAddAsTab: true,
  },
  [ViewType.ASSISTANCE]: {
    title: msg`Assistance`,
    iconName: 'Hand',
    tabLocation: 'dedicated',
    canAddAsTab: true,
  },
  [ViewType.SURVEY]: {
    title: msg`Survey`,
    iconName: 'ListChecks',
    tabLocation: 'overview',
    canAddAsTab: false,
  },
  [ViewType.HOOKS]: {
    title: msg`Hooks`,
    iconName: 'Webhook',
    tabLocation: 'dedicated',
    canAddAsTab: false, // Only accessible via dev menu, not as dock tab
  },
  [ViewType.MACHINE]: {
    title: msg`Machine`,
    iconName: 'Cpu',
    tabLocation: 'dedicated',
    canAddAsTab: true,
  },
  [ViewType.EXPLORER]: {
    title: msg`Files`,
    iconName: 'FolderOpen',
    tabLocation: 'dedicated',
    canAddAsTab: true,
    scopeKeyed: true,
  },
  // ViewType.SKILLS removed — Skills folded into the Assets browser
  // (/dock/assets/list/skill). The enum value is retained in the SDK for
  // back-compat with persisted DockPointers but the registry no longer
  // surfaces it as a navigable view.
  [ViewType.AI_CONFIG]: {
    title: msg`AI Configuration`,
    iconName: 'Settings',
    tabLocation: 'dedicated',
    canAddAsTab: true,
  },
  [ViewType.SHOW]: {
    title: msg`Show`,
    iconName: 'Eye',
    tabLocation: 'dedicated',
    canAddAsTab: false,
  },
  // A question waiting on a person. Never a tab: it replaces the content area
  // (dock) or is the whole window (`win/`, when no tab was listening), and it
  // stops existing once answered.
  [ViewType.ASK]: {
    title: msg`Ask`,
    iconName: 'MessageCircleQuestion',
    tabLocation: 'dedicated',
    canAddAsTab: false,
    // No workspace frame around the question; the rail and tab strip stay.
    chrome: 'fullbleed',
  },
  [ViewType.APPS]: {
    title: msg`App`,
    iconName: 'Sparkles',
    tabLocation: 'dedicated',
    canAddAsTab: false,
    // Pointer is `<uname>/<routerPath>`: the app is the host, its internal route
    // is sub-state the guest repoints on every `navigate-app` message.
    foldsSubPointer: true,
  },
  [ViewType.GRAPH]: {
    title: msg`Graph`,
    iconName: 'Workflow',
    tabLocation: 'dedicated',
    canAddAsTab: true,
  },
  [ViewType.WORLDVIEW]: {
    title: msg`WorldView`,
    iconName: 'GitGraph',
    tabLocation: 'dedicated',
    canAddAsTab: true,
  },
  [ViewType.ORGANIZATION]: {
    title: msg`Organization`,
    iconName: 'Building2',
    tabLocation: 'dedicated',
    canAddAsTab: true,
  },
  [ViewType.TAG]: {
    title: msg`Tags`,
    iconName: 'Tag',
    screenFor: (pointer) =>
      /^blocks(\/|$)/.test(pointer) ? { title: msg`Statements`, iconName: 'flowpad.statements' } : undefined,
    tabLocation: 'dedicated',
    canAddAsTab: false,
    // <tag> in the pointer is in-view focus navigation — every focused
    // tag folds into one tab chip (PREFERENCES precedent).
    foldsPointer: true,
  },
  [ViewType.CREDENTIALS]: {
    title: msg`Credentials`,
    iconName: 'KeyRound',
    tabLocation: 'dedicated',
    canAddAsTab: false,
    // The pointer is internal tab + project selection, so every combination
    // folds into one chip rather than spawning a tab per tab (PREFERENCES
    // precedent).
    foldsPointer: true,
  },
  // Hub LLM endpoints (page=hub). Pointer = `<id>[/<overview|usage|models>]`:
  // in-view selection + tab, so it folds into one chip (CREDENTIALS precedent).
  // `api[/…]` is the Cloud APIs side of the same screen (`llm-endpoints-pointer`), named as its header is.
  [ViewType.LLM_ENDPOINTS]: {
    title: msg`LLM Endpoints`,
    screenFor: (pointer) => (/^api(\/|$)/.test(pointer) ? { title: msg`Cloud API Endpoints` } : undefined),
    iconName: 'Waypoints',
    tabLocation: 'dedicated',
    canAddAsTab: false,
    foldsPointer: true,
  },
  // Hub token plan (page=hub). Pointer = the scope (`me` | `team[/<id>]` | `org`):
  // an in-view selection, so it folds into one chip (LLM_ENDPOINTS precedent).
  [ViewType.TOKEN_PLAN]: {
    title: msg`Token plan`,
    iconName: 'Gauge',
    tabLocation: 'dedicated',
    canAddAsTab: false,
    foldsPointer: true,
  },
  // Email notification rules (page=hub; the desktop serves the hub page too, so one view).
  // Pointer = a rule key (`notification.email.issue.budget_exhausted[.<type>.id.<uuid>]`):
  // an in-view selection, so it folds into one chip (TOKEN_PLAN precedent).
  [ViewType.NOTIFICATIONS]: {
    title: msg`Notifications`,
    iconName: 'BellOff',
    tabLocation: 'dedicated',
    canAddAsTab: false,
    foldsPointer: true,
  },
  // What funds this machine's harnesses (page=desk, NOT hub: a device token, a stored key
  // and the endpoint binding are all box facts, and the producing box action 404s on the
  // hub). Pointer = `<section>[/<key>]`, an in-view selection, so it folds into one chip.
  [ViewType.LLM_SOURCES]: {
    title: msg`Token sources`,
    // An LLM is not a key — a source may be a device login or a hub endpoint. Sparkles is
    // the LLM glyph (LLM_SETUP wears it too).
    iconName: 'Sparkles',
    tabLocation: 'dedicated',
    canAddAsTab: true,
    foldsPointer: true,
  },
  // The chooser `flow llm set auto` opens when the box can fund nothing. `canAddAsTab` is
  // false: it is a one-question screen you pass through once, not somewhere to keep open —
  // LLM_SOURCES is the screen you come back to.
  [ViewType.LLM_SETUP]: {
    title: msg`Set up LLM`,
    iconName: 'Sparkles',
    tabLocation: 'dedicated',
    canAddAsTab: false,
    foldsPointer: false,
  },
  // The Flowpad Assistant popped out of its floating window. Never a tab: it is
  // opened in `win/`, where it IS the window (ASK precedent).
  [ViewType.ASSISTANT]: {
    title: msg`Flowpad Assistant`,
    iconName: 'MessageCircle',
    tabLocation: 'dedicated',
    canAddAsTab: false,
    chrome: 'fullbleed',
  },
  // A process shown as the Vibe workspace: chat + Display + its nested child tabs.
  // `DockPointer.tabHash` folds it onto the process's SHELL identity — one process,
  // one Tab row, re-pointed between the two.
  [ViewType.VIBE]: {
    title: msg`Vibe`,
    iconName: 'Sparkles',
    tabLocation: 'dedicated',
    canAddAsTab: false,
    hostsTabs: true,
  },
  // Inbound routing (page=hub AND desk): the hub's webhook claims and where each one's messages go. No pointer.
  [ViewType.INBOUND]: {
    title: msg`Channels`,
    iconName: 'Webhook',
    tabLocation: 'dedicated',
    canAddAsTab: false,
  },
  // The help button's two lists at full size (page=hub and desk). Pointer = the tab (`open`), folded.
  [ViewType.MY_TASKS]: {
    title: msg`My tasks`,
    iconName: 'ListTodo',
    tabLocation: 'dedicated',
    canAddAsTab: false,
    foldsPointer: true,
  },
  // Machines (page=hub): sandboxes and connected computers. No pointer.
  [ViewType.MACHINES]: {
    title: msg`Machines`,
    iconName: 'Monitor',
    tabLocation: 'dedicated',
    canAddAsTab: false,
  },
  [ViewType.SUBGRAPH]: {
    title: msg`Subgraph`,
    iconName: 'Workflow',
    tabLocation: 'dedicated',
    canAddAsTab: false,
    foldsPointer: true,
  },
  [ViewType.K_BROWSER]: {
    title: msg`Knowledge Browser`,
    iconName: 'Brain',
    tabLocation: 'dedicated',
    canAddAsTab: true,
  },
  [ViewType.LENS]: {
    title: msg`Lens`,
    iconName: 'Eye',
    tabLocation: 'dedicated',
    canAddAsTab: false,
  },
  // ViewType.SESSION removed — legacy /dock/session URLs redirect to
  // /dock/shell/<agentic_process>. The old live-workflow viewer is gone.
  [ViewType.TASKS]: {
    title: msg`Tasks`,
    iconName: 'CheckSquare',
    tabLocation: 'dedicated',
    canAddAsTab: false,
  },
  [ViewType.SETTINGS]: {
    title: msg`Settings`,
    iconName: 'Settings',
    tabLocation: 'dedicated',
    canAddAsTab: false,
  },
  [ViewType.PREFERENCES]: {
    title: msg`Preferences`,
    iconName: 'Settings',
    tabLocation: 'dedicated',
    canAddAsTab: false,
    foldsPointer: true,
  },
  [ViewType.AGENTIC_PROCESS]: {
    title: msg`Process`,
    iconName: 'Monitor',
    tabLocation: 'dedicated',
    canAddAsTab: false,
  },
  [ViewType.LIVE_SESSION]: {
    title: msg`Live Session`,
    iconName: 'Activity',
    tabLocation: 'dedicated',
    canAddAsTab: false,
  },
  [ViewType.SUPPORT_DESK]: {
    title: msg`Help desk`,
    iconName: 'LifeBuoy',
    tabLocation: 'dedicated',
    canAddAsTab: true,
  },
  [ViewType.HELPDESK]: {
    title: msg`Help desk`,
    iconName: 'LifeBuoy',
    tabLocation: 'dedicated',
    canAddAsTab: true,
    // Reading a guide must not mint a tab per article — the portal is one
    // destination. NOT `chrome: 'fullbleed'`, which would drop the tab chip
    // entirely (DockPointer.tabHash returns null for it).
    foldsPointer: true,
  },
  [ViewType.SEARCH]: {
    title: msg`Search`,
    iconName: 'SearchIcon',
    tabLocation: 'dedicated',
    canAddAsTab: false,
  },
  [ViewType.AUTOMATIONS]: {
    title: msg`Automations`,
    iconName: 'Zap',
    tabLocation: 'dedicated',
    canAddAsTab: true,
    // The pointer is the place — the list, `runs`, `bus` (automations-pointer.ts) —
    // so every level folds into one chip.
    foldsPointer: true,
    updatesItself: true,
  },
  [ViewType.CAPABILITIES]: {
    title: msg`Capabilities`,
    iconName: 'BadgeCheck',
    tabLocation: 'dedicated',
    canAddAsTab: true,
  },
  [ViewType.GRAPH_WORKFLOWS]: {
    title: msg`Graph Workflows`,
    iconName: 'Workflow',
    tabLocation: 'dedicated',
    canAddAsTab: true,
  },
  // `Antenna` matches DATA_SOURCE.icon in the backend TypeInfo, so the tab chip
  // and the type glyph (which comes from the registry via iconForType) agree.
  [ViewType.DATA_SOURCES]: {
    title: msg`Data sources`,
    iconName: 'Antenna',
    tabLocation: 'dedicated',
    canAddAsTab: true,
    // The pointer is the drivers list / one driver nested under the sources
    // (data-sources-pointer.ts), so every level folds into one chip.
    foldsPointer: true,
  },
  [ViewType.ASSET_LIST]: {
    title: msg`Assets`,
    iconName: 'Table',
    tabLocation: 'dedicated',
    canAddAsTab: true,
  },
  // `Brain` matches RAG_INDEX.icon in the backend TypeInfo, so the tab chip and the type glyph
  // (which comes from the registry via iconForType) agree.
  [ViewType.RAG]: {
    title: msg`Search indexes`,
    iconName: 'Brain',
    tabLocation: 'dedicated',
    canAddAsTab: true,
  },
  [ViewType.SCHEMA_TREE]: {
    title: msg`Data model`,
    iconName: 'ListTree',
    tabLocation: 'dedicated',
    canAddAsTab: true,
    // A project's screen: the project is the address's scope, so there is one chip per
    // project and the pointer (the kinds unfolded down to the selection) stays in it.
    scopeKeyed: true,
  },
  [ViewType.PROCESS_RUNS]: {
    title: msg`Runs`,
    iconName: 'History',
    tabLocation: 'dedicated',
    canAddAsTab: true,
  },
  [ViewType.ICON_BUILDER]: {
    title: msg`Icon Builder`,
    iconName: 'WandSparkles',
    tabLocation: 'dedicated',
    canAddAsTab: true,
    updatesItself: true,
  },
  [ViewType.PLAN]: {
    title: msg`Plan`,
    iconName: 'FileText',
    tabLocation: 'overview',
    canAddAsTab: false,
  },
  [ViewType.ASSETS]: {
    title: msg`Assets`,
    iconName: 'BookOpen',
    tabLocation: 'dedicated',
    canAddAsTab: true,
    scopeKeyed: true,
  },
  [ViewType.PROJECT]: {
    title: msg`Collaboration`,
    iconName: 'Users',
    tabLocation: 'dedicated',
    canAddAsTab: true,
  },
  [ViewType.AGENT]: {
    title: msg`Agent`,
    iconName: 'Bot',
    tabLocation: 'dedicated',
    canAddAsTab: false,
  },
  [ViewType.STREAM_INBOX]: {
    title: msg`Stream Inbox`,
    iconName: 'Mail',
    tabLocation: 'dedicated',
    canAddAsTab: false,
  },
  [ViewType.CALENDAR]: {
    title: msg`Calendar`,
    iconName: 'CalendarDays',
    tabLocation: 'dedicated',
    canAddAsTab: true,
    // The pointer is the entry open beside the list: one chip for both.
    foldsPointer: true,
  },
  [ViewType.CONVERSATION]: {
    title: msg`Conversation`,
    iconName: 'MessageSquare',
    tabLocation: 'dedicated',
    canAddAsTab: false,
    // Pointer is `<conversationId>[/message/<messageId>]`: the message is a
    // selected bubble inside the conversation, the same kind of sub-state
    // `thread`/`agentId` already ride as options.
    foldsSubPointer: true,
    phoneHeader: 'own',
  },
  [ViewType.SPEC]: {
    title: msg`Spec`,
    iconName: 'FileText',
    tabLocation: 'dedicated',
    canAddAsTab: false,
  },
  [ViewType.GRAPH_CONTEXT]: {
    title: msg`Context`,
    iconName: 'flowpad.context',
    tabLocation: 'dedicated',
    canAddAsTab: false,
  },
  [ViewType.DIAGNOSIS]: {
    title: msg`Diagnosis`,
    iconName: 'Stethoscope',
    tabLocation: 'dedicated',
    canAddAsTab: false,
  },
  [ViewType.DESKTOP]: {
    title: msg`Desktop`,
    iconName: 'LayoutGrid',
    tabLocation: 'dedicated',
    canAddAsTab: true,
    // One Desktop tab per scope: the global desktop (`desktop|all`) and a
    // project-scoped one (`desktop|project:<id>`) are distinct chips, and the
    // scope persists on the stored pointer so reopen restores the filter.
    scopeKeyed: true,
  },
};

/**
 * The view's display title, translated.
 *
 * `VIEWER_REGISTRY` is module-level, so its titles are held as lazy `msg`
 * descriptors — an eager macro out there would bind the language at import and
 * never follow a locale switch. Read a title through here rather than off
 * `.title`, so the resolution happens once, at render, in one place.
 */
export function viewerTitle(
  viewType: ViewType | string | null | undefined,
  pointer?: string | null,
): string | undefined {
  if (!viewType) return undefined;
  const meta = VIEWER_REGISTRY[viewType as ViewType];
  const descriptor = (pointer ? meta?.screenFor?.(pointer)?.title : undefined) ?? meta?.title;
  return descriptor ? i18n._(descriptor) : undefined;
}

/** The view's glyph, as the screen its pointer shows is drawn. */
export function viewerIconName(
  viewType: ViewType | string | null | undefined,
  pointer?: string | null,
): ViewerMeta['iconName'] | undefined {
  const meta = viewType ? VIEWER_REGISTRY[viewType as ViewType] : undefined;
  return (pointer ? meta?.screenFor?.(pointer)?.iconName : undefined) ?? meta?.iconName;
}

/** Is this view a HOST tab (it draws its own nested strip of child tabs)? The one
 *  read of `ViewerMeta.hostsTabs`; which children a host accepts lives in
 *  `navigation/tab-hosts.ts`. */
export function viewHostsTabs(viewType: ViewType | string | null | undefined): boolean {
  return !!viewType && !!VIEWER_REGISTRY[viewType as ViewType]?.hostsTabs;
}
