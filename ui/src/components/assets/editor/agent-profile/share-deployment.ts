/**
 * Sharing a deployment by email: `deployment.inviteMember(email, runner)`, i.e. `POST /graph/deployment/<id>/members`.
 * The hub provisions an account for an unknown address, writes the role and sends the mail.
 *
 * `runner` on the hub's `deployment` policy: use this deployment, and nothing on the agent itself (its instructions,
 * its files). Same shape as `share-endpoint.ts`, which this module mirrors.
 */
import { Role, type Deployment } from '@sdk';

import { errorDetail, errorStatus } from '@src/lib/error-message';

export const DEPLOYMENT_SHARE_ROLE = Role.RUNNER;

export interface ShareDeploymentFailure {
  email: string;
  reason: string;
}

export interface ShareDeploymentOutcome {
  granted: string[];
  failed: ShareDeploymentFailure[];
}

/** The hub refuses to re-invite an existing member (400 naming `change_role`) — access is already there. */
function isAlreadyMember(error: unknown): boolean {
  return errorStatus(error) === 400 && /change_role/i.test(errorDetail(error));
}

export function shareDeploymentFailureText(error: unknown, fallback: string): string {
  const status = errorStatus(error);
  const detail = errorDetail(error);
  if (status === 401) return 'Sign in to share this agent';
  if (status === 403) return detail || 'Only its owner can share it';
  // The role is granted before the mail step, so a 5xx here is a failed email, not a failed share.
  if (status >= 500) return 'Access granted, but the invitation email failed to send';
  return detail || fallback;
}

/** Invite every address independently; one rejection never aborts the rest. */
export async function shareDeploymentByEmail(
  deployment: Pick<Deployment, 'inviteMember'>,
  emails: string[],
): Promise<ShareDeploymentOutcome> {
  const results = await Promise.allSettled(
    emails.map((email) => deployment.inviteMember(email, DEPLOYMENT_SHARE_ROLE)),
  );
  const outcome: ShareDeploymentOutcome = { granted: [], failed: [] };
  results.forEach((result, i) => {
    const email = emails[i];
    if (result.status === 'fulfilled' || isAlreadyMember(result.reason)) {
      outcome.granted.push(email);
    } else {
      outcome.failed.push({ email, reason: shareDeploymentFailureText(result.reason, 'Could not share') });
    }
  });
  return outcome;
}
