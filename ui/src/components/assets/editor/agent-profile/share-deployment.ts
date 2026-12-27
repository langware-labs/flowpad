/**
 * Sharing a deployment by email: `deployment.inviteMember(email, runner)`, i.e. `POST /graph/deployment/<id>/members`.
 * The hub provisions an account for an unknown address, writes the role and sends the mail.
 *
 * `runner` on the hub's `deployment` policy: use this deployment, and nothing on the agent itself (its instructions,
 * its files).
 */
import { Role, roleCapabilities, type Deployment } from '@sdk';

import { errorDetail, errorStatus } from '@src/lib/error-message';

export const DEPLOYMENT_SHARE_ROLE = Role.RUNNER;

export interface ShareDeploymentOutcome {
  granted: string[];
  failed: { email: string; error: unknown }[];
}

/** The hub refuses to re-invite an existing member (400 naming `change_role`), whatever role they hold. */
export function isAlreadyMember(error: unknown): boolean {
  return errorStatus(error) === 400 && /change_role/i.test(errorDetail(error));
}

type Shared = Pick<Deployment, 'inviteMember' | 'fetchMembers' | 'setMemberRole'>;

/** Invite one address. A member already is in only with a role that can use the deployment: else they get it now. */
async function letIn(deployment: Shared, email: string): Promise<void> {
  try {
    await deployment.inviteMember(email, DEPLOYMENT_SHARE_ROLE);
  } catch (error) {
    if (!isAlreadyMember(error)) throw error;
    const member = (await deployment.fetchMembers({ cache: false })).find((m) => m.email?.toLowerCase() === email);
    const roles = member?.roles ?? [];
    if (roleCapabilities(roles).has(DEPLOYMENT_SHARE_ROLE)) return;
    if (!member?.user_id) throw error;
    await deployment.setMemberRole(member.user_id, [...roles, DEPLOYMENT_SHARE_ROLE]);
  }
}

/** Invite every address (lowercase) independently; one rejection never aborts the rest. */
export async function shareDeploymentByEmail(deployment: Shared, emails: string[]): Promise<ShareDeploymentOutcome> {
  const results = await Promise.allSettled(emails.map((email) => letIn(deployment, email)));
  const outcome: ShareDeploymentOutcome = { granted: [], failed: [] };
  results.forEach((result, i) => {
    if (result.status === 'fulfilled') outcome.granted.push(emails[i]);
    else outcome.failed.push({ email: emails[i], error: result.reason });
  });
  return outcome;
}
