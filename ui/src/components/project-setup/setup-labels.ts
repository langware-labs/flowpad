import { msg } from '@lingui/core/macro';
import type { MessageDescriptor } from '@lingui/core';
import type { ProjectSetupRequirement } from '@sdk';

/** Only connections send a group. The empty string explicitly selects the default group. */
export const connectionGroup = (req: ProjectSetupRequirement) =>
  req.credential_kind === 'oauth' ? req.group ?? '' : undefined;

/** A row's identity among a project's setup rows (a React key, a selection). */
export const rowKey = (req: ProjectSetupRequirement) =>
  JSON.stringify([req.kind, req.typeid, req.name, connectionGroup(req)]);

/** A row's test-id suffix: a credential by its name, anything else by kind and name (a credential and the
 *  data source using it can share a name). */
export const rowId = (req: ProjectSetupRequirement) => {
  if (req.group) return `${req.name}:${req.group}`;
  return req.kind === 'pack' ? req.name : `${req.kind}-${req.name}`;
};

/** Who uses a row, as "Used by:" lists it — empty when it is only the project itself, which says nothing. */
export const usedByOf = (req: ProjectSetupRequirement) =>
  req.used_by.some((name) => name !== 'project') ? req.used_by.join(', ') : '';

/** A root's kind, as "Removes: Gmail (data source)" names it. */
export const ROOT_KIND: Record<string, MessageDescriptor> = {
  data_source: msg`data source`,
  agent: msg`agent`,
  webapp: msg`web app`,
  dependency: msg`package`,
  credential: msg`credential`,
};

/** What a setup step is, as its row's chip names it. A credential pack is a Connection when it is a sign-in. */
export function stepKind(req: ProjectSetupRequirement): MessageDescriptor {
  if (req.kind === 'pack') return req.credential_kind === 'oauth' ? msg`Connection` : msg`Credential`;
  return STEP_KIND[req.kind] ?? msg`Package`;
}

const STEP_KIND: Record<string, MessageDescriptor> = {
  source: msg`Data source`,
  webapp: msg`Web app`,
  dependency: msg`Package`,
  tool: msg`Tool`,
  automation: msg`Automation`,
};
