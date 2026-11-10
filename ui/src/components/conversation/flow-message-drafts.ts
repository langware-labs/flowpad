import type { FlowMessage } from '@sdk';

/** URL pointing at the local-only `.flowmsg` zip download for `messageId`. */
export { localFlowMessageBundleUrl as localBundleUrl } from '@sdk';

/** Delete a draft FlowMessage entity. */
export async function discardDraftFlowMessage(fm: FlowMessage): Promise<void> {
  await fm.delete();
}
