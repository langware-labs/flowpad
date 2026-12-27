import { t } from '@lingui/core/macro';
import {
  Agent,
  AgenticProcess,
  archiveConversation,
  dataManager,
  ExpressionNode,
  FLOWPAD_ASSISTANT_PROJECT_UNAME,
  helpRequestDiagnosis,
  helpRequestFix,
  helpRequestHeld,
  helpRequestReport,
  helpRequestShare,
  isValidEntityId,
  Issue,
  ProcessKind,
  Project,
  QueryFilter,
  QueryRequest,
  TypeId,
  type FlowMessage,
  type IssueManualStatus,
} from '@sdk';
import apiClient from '@sdk/client';
import { resolveFixPointer } from '@src/components/asset-counters/issue-counters';
import { openWikiModal } from '@src/components/wiki-tip';
import { errorStatus } from '@src/lib/error-message';
import { entityDock } from '@src/lib/hub-page-url';
import { DockPointer } from '@src/navigation/DockPointer';
import { useDiagnosisLinks } from '@src/notifications/alerts-store';
import { mostRecentProcess } from '@src/utils/process-recency';
import type { Action, ActionContext } from './actions';

/** How long the person must have been in this window before Approve counts: a page can bring the window under a press
 *  meant for something else. The app holds its own row to the same time (`conversation-app-access`). */
const IN_WINDOW_MS = 1000;
const DECISIONS = ['approve', 'reject', 'remove'] as const;

const MOVES: readonly IssueManualStatus[] = ['in_progress', 'closed', 'open'];

function issueOf(message: FlowMessage) {
  const issue = message.issue_reply;
  if (!issue) throw new Error('This message is about no issue');
  return { issue, id: issue.issue_typeid.startsWith(`${Issue.type}-`) ? issue.issue_typeid.slice(Issue.type.length + 1) : '' };
}

/** The sessions these reports were already asked about in. */
function sessionsAbout(reports: string[]) {
  const query = new QueryFilter({
    match: new ExpressionNode({
      op: '$AND',
      operands: [
        new ExpressionNode({ op: '$EQ', operands: ['process_type', ProcessKind.Analysis] }),
        new ExpressionNode({ op: '$IN', operands: ['target_typeid_str', reports] }),
      ],
    }),
  });
  return AgenticProcess.query<AgenticProcess>(new QueryRequest({ type: AgenticProcess.type, scope: [], query }), true);
}

async function askAbout({ conversation, navigation }: ActionContext, report: string) {
  const session = mostRecentProcess(await sessionsAbout([report]));
  if (session?.id) return void (await navigation.openShellProcess(session.id));
  const project = await dataManager.getByTypeId<Project>(new TypeId(Project.type, `@${FLOWPAD_ASSISTANT_PROJECT_UNAME}`));
  if (!project?.fs_storage_mount_path) throw new Error(t`Could not open the session`);
  await AgenticProcess.launch({
    workerType: 'claude_code',
    workdir: project.fs_storage_mount_path,
    projectId: project.id,
    launchPrompt: t`This is what my automation "${conversation.title ?? ''}" reported (${report}, attached as context). Read it, then wait for my questions.`,
    enableAssistant: true,
    sharedContextEntities: [report],
    processType: ProcessKind.Analysis,
    target: report,
  });
}

function itReplyOf(message: FlowMessage) {
  if (!message.it_reply || !message.sender_id) throw new Error('This message is no answer of a machine');
  return { reply: message.it_reply, agent: new Agent({ id: message.sender_id }) };
}

async function openMachine(message: FlowMessage) {
  const { reply, agent } = itReplyOf(message);
  // Opened in the press, filled after the call: a window opened after an await is eaten by popup blockers.
  const tab = window.open('about:blank', '_blank');
  const { workspace_url: url } = await agent.managePublicDeployment(reply.node_typeid, 'open').catch((error) => {
    tab?.close();
    throw error;
  });
  if (url && tab) tab.location.href = url;
  else tab?.close();
}

/** What a shipped app may do: each runs the SDK function its screen always ran. */
export const SHIPPED_APP: Record<string, Action> = {
  'automation.open': ({ conversation, navigation }) =>
    navigation.openDock(DockPointer.forAutomations({ trigger: conversation.automationId ?? '' })),
  'automation.state': async (_, args) => ({
    asked: (await sessionsAbout((args.reports as unknown[]).map(String))).map((session) => session.target_typeid_str),
  }),
  'automation.ask': (context, args) => askAbout(context, String(args.report)),

  'issue.set_status': ({ message }, args) => {
    const status = MOVES.find((move) => move === args.status);
    if (!status) throw new Error(`No such status: ${String(args.status)}`);
    return Issue.setStatus(issueOf(message(args.message)).id, status);
  },
  'issue.open': ({ message, navigation }, args) => {
    const { id } = issueOf(message(args.message));
    if (id) navigation.openDockOnThisPage(entityDock(Issue.type, id));
  },
  'issue.fix': async ({ message, navigation }, args) => {
    const { issue } = issueOf(message(args.message));
    const to = await resolveFixPointer(issue);
    if (to) navigation.openDockOnThisPage(to);
  },

  'help.state': ({ conversation }) => helpRequestDiagnosis(conversation.id),
  'help.held': ({ conversation }) => helpRequestHeld(conversation.id),
  'help.fix': ({ conversation }) => helpRequestFix(conversation.id),
  'help.ask': ({ conversation }) => helpRequestReport(conversation.id),
  'help.share': ({ conversation }, args) =>
    helpRequestShare(conversation.id, Array.isArray(args.left_out) ? args.left_out.map(String) : []),
  'help.done': async ({ conversation }) => {
    await archiveConversation({ conversation_id: conversation.id });
    useDiagnosisLinks.getState().markDone(conversation.id);
  },
  'help.open_session': ({ navigation }, args) => navigation.openShellProcess(String(args.process)),

  'it.enable_and_run': async ({ conversation, message }, args) => {
    const { reply, agent } = itReplyOf(message(args.message));
    await agent.setItSessions([reply.node_typeid], true);
    await agent.itRerun(conversation.id, [reply.node_typeid], reply.send_id ?? null);
  },
  'it.open_machine': ({ message }, args) => openMachine(message(args.message)),
  'it.about': () => openWikiModal('IT Enabled'),

  // Every page that asked since Flowpad started. Null: this window is itself a page that was let in, and only
  // Flowpad's own window answers.
  'page_access.state': () =>
    apiClient.get('/api/v1/page-access').catch((error) => {
      if (errorStatus(error) === 403) return null;
      throw error;
    }),
  'page_access.decide': ({ focusedFor }, args) => {
    const decision = DECISIONS.find((one) => one === args.decision);
    const id = String(args.request);
    if (!decision || !isValidEntityId(id)) throw new Error(`No such answer: ${String(args.decision)} ${id}`);
    if (decision === 'approve' && focusedFor() < IN_WINDOW_MS) throw new Error(t`Read the request first, then approve it.`);
    return apiClient.post(`/api/v1/page-access/${id}`, { decision });
  },
};
