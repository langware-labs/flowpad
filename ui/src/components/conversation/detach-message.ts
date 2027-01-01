import { t } from '@lingui/core/macro';
import { FlowMessage, TypeId, type AgenticProcess } from '@sdk';
import { notify } from '@src/notifications';

/** Undo of a worker started on a message: the message leaves the session's
 *  context, and with it the session's chip leaves the message. Resolves to whether it did. */
export async function detachMessageFromSession(session: AgenticProcess, messageId: string): Promise<boolean> {
  try {
    await session.unshareContextEntities(new TypeId(FlowMessage.type, messageId));
    return true;
  } catch (err) {
    console.error('[detach-message] detach message failed', err);
    notify.error({ title: t`Could not detach the message from the session` });
    return false;
  }
}
