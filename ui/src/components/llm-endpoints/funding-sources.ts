import type { LLMEndpoint } from '@sdk';

/** The endpoints a visitor budget may be carved from: enabled, and the caller may ALLOCATE from them
 * (the hub's `agent._source_refusal`). One rule for every screen that funds a deployment. */
export function fundingSources(endpoints: LLMEndpoint[]): LLMEndpoint[] {
  return endpoints.filter((e) => e.enabled !== false && e.isAllowedAction('allocate'));
}
