import { Prompt, TypeId, isImagePath, type FlowMessage } from '@sdk';
import {
  AttachmentType,
  attachmentDataString,
  isPromptAttachment,
  promptEntityIdOf,
  type Attachment,
} from '@sdk/entities/flow-message';

export { isPromptAttachment, promptEntityIdOf };

/** VFS prefix under which a prompt's uploaded files live (mirrors the backend
 *  ``PROMPT_FILE_VFS_PREFIX``). */
export const PROMPT_FILE_PREFIX = 'prompt/';

/** A prompt-file attachment whose bytes are an image — e.g. a screenshot
 *  attached to a prompt. These render as real image attachment chips (rich
 *  card + download + lightbox), not as a filename in the prompt row. */
export function isImagePromptFileAttachment(a: Attachment): boolean {
  if (a.attachment_type !== AttachmentType.PROMPT) return false;
  const d = attachmentDataString(a);
  return d.startsWith(PROMPT_FILE_PREFIX) && isImagePath(d);
}

export function isPromptEntityAttachment(a: Attachment): boolean {
  return promptEntityIdOf(a) !== null;
}

/** Every prompt attachment (both generations) on the message. */
export function promptAttachmentsOf(fm: FlowMessage | null | undefined): Attachment[] {
  return (fm?.attachment ?? []).filter(isPromptAttachment);
}

/** True when the message carries a prompt — i.e. it is a session turn. */
export function isPromptMessage(fm: FlowMessage | null | undefined): boolean {
  return promptAttachmentsOf(fm).length > 0;
}

/** TypeId of the first prompt-entity attachment, or null. */
export function flowMessagePromptEntityTypeId(fm: FlowMessage | null | undefined): TypeId | null {
  for (const att of fm?.attachment ?? []) {
    const id = promptEntityIdOf(att);
    if (id) return new TypeId(Prompt.type, id);
  }
  return null;
}
