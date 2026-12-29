/**
 * Sharing an agent shares its project: an agent is files of its project, so there is no having one without the other.
 * The people join the project with a role on all of it, and the message they get names the agent and opens it there.
 */
import { dataContext, roleCapabilities, type Agent, type Project, type TypeId } from '@sdk';

import { withVersionChoice } from '@src/components/version-choice/version-choice';

import { isAlreadyMember } from './share-deployment';

/** What the people get, on the agent and on the rest of its project. */
export enum AgentAccess {
  View = 'reader',
  Edit = 'editor',
}

export interface ShareAgentOutcome {
  /** An email, a user id or a team typeid, as given. */
  shared: string[];
  failed: { who: string; error: unknown }[];
}

/** Where the invitation lands (`ProjectShareLanding`): the project, which the desktop then opens on the agent. */
export const agentShareLandingPath = (projectId: string, agent: TypeId) =>
  `/project/${projectId}?opens=${agent.toString()}`;

type Shared = Pick<Project, 'id' | 'inviteMember' | 'addGroupMember' | 'fetchMembers' | 'setMemberRole'>;

/** What is sent to people is the project as it is on this computer now. On the hub it is the published one already. */
export async function publishForSharing(agent: Agent, commitChanges: boolean): Promise<void> {
  if (dataContext.caps.localFiles) await withVersionChoice(() => agent.publishForSharing({ commitChanges }));
}

/** Invite *people* (emails, or hub user ids) and grant *teams*, each on its own: one refusal never stops the rest. */
export async function shareAgent(
  project: Shared,
  agent: TypeId,
  { people, teams, access }: { people: string[]; teams: TypeId[]; access: AgentAccess },
): Promise<ShareAgentOutcome> {
  const opts = { opens: agent, callbackOverride: agentShareLandingPath(project.id, agent) };

  /** Someone in the project already is told about this agent too; one who may do less is given *access* first. */
  const invite = async (person: string) => {
    try {
      await project.inviteMember(person, access, opts);
    } catch (error) {
      if (!isAlreadyMember(error)) throw error;
      const members = await project.fetchMembers({ cache: false });
      const member = members.find((m) => m.user_id === person || m.email?.toLowerCase() === person.toLowerCase());
      if (!member?.user_id) throw error;
      await project.setMemberRole(member.user_id, access);
      await project.inviteMember(person, access, opts);
    }
  };

  /** A grant replaces what the team held now, so the roster is read afresh: a team that may do more keeps it. */
  const grant = async (team: TypeId) => {
    const members = await project.fetchMembers({ cache: false });
    const held = members.find((m) => m.type === team.type && m.id === team.id)?.roles ?? [];
    await project.addGroupMember(team, roleCapabilities(held).has(access) ? held : access, opts);
  };

  const asked = [
    ...people.map((person) => ({ who: person, run: () => invite(person) })),
    ...teams.map((team) => ({ who: team.toString(), run: () => grant(team) })),
  ];
  const results = await Promise.allSettled(asked.map(({ run }) => run()));
  const outcome: ShareAgentOutcome = { shared: [], failed: [] };
  results.forEach((result, i) => {
    if (result.status === 'fulfilled') outcome.shared.push(asked[i].who);
    else outcome.failed.push({ who: asked[i].who, error: result.reason });
  });
  return outcome;
}
