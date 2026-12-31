/** Why an assistant stopped, in the words every token source screen uses. */
import { i18n } from '@lingui/core';
import { msg } from '@lingui/core/macro';
import { LLMSourceRefusal } from '@sdk';

const LOGIN_GONE: ReadonlySet<string> = new Set([
  LLMSourceRefusal.SignedOut,
  LLMSourceRefusal.LoginNotChecked,
  LLMSourceRefusal.LoginFailed,
  LLMSourceRefusal.SigningIn,
]);

/** `starting`: nothing ran yet, a new chat was refused. `waiting`: said in the chat, where a message is held. */
export type PauseMoment = 'running' | 'starting' | 'waiting';

export function pauseWords(code: string, h: string, moment: PauseMoment, until: string) {
  if (code === (LLMSourceRefusal.PlanLimit as string)) {
    const title = i18n._(msg`${h} plan limit reached`);
    if (moment === 'waiting')
      return {
        title,
        text: until
          ? i18n._(msg`It resets at ${until}. Your message is waiting.`)
          : i18n._(msg`Your message is waiting.`),
      };
    return {
      title,
      text: until
        ? i18n._(
            msg`Your ${h} plan has no tokens left until ${until}, so the assistant has paused. Your work is saved.`,
          )
        : i18n._(msg`Your ${h} plan has no tokens left, so the assistant has paused. Your work is saved.`),
    };
  }
  if (LOGIN_GONE.has(code)) {
    const title = i18n._(msg`${h} is signed out`);
    if (moment === 'starting')
      return { title, text: i18n._(msg`Your ${h} login expired. Sign in to start this chat; what you wrote is kept.`) };
    if (moment === 'waiting')
      return {
        title,
        text: i18n._(msg`Your ${h} login expired. Your message is waiting and your work is saved.`),
      };
    return {
      title,
      text: i18n._(msg`Your ${h} login expired, so the assistant has paused. Your work is saved.`),
    };
  }
  return {
    title: i18n._(msg`${h} has nothing to run on`),
    text:
      moment === 'starting'
        ? i18n._(msg`Pick what it should use to start this chat; what you wrote is kept.`)
        : i18n._(msg`The source it used cannot pay any more, so the assistant has paused. Your work is saved.`),
  };
}

/** "resets 3pm (Asia/Jerusalem)" → "3:00 PM". Any other wording is kept as the assistant said it. */
export function resetTime(said: string): string {
  const at = /\bresets?(?: at)? ([^()·|\n]+?)\s*(?:\(|·|\||\n|\.?$)/i.exec(said)?.[1]?.trim() ?? '';
  const clock = /^(\d{1,2})(?::(\d{2}))?\s*([ap])\.?m\.?$/i.exec(at);
  return clock ? `${clock[1]}:${clock[2] ?? '00'} ${clock[3].toUpperCase()}M` : at;
}
