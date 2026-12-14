import { LONG_ADDRESS } from '@src/lib/link-kind';

/** `text` with `rewrite` applied to everything outside its code fences. */
function outsideFences(text: string, rewrite: (part: string) => string): string {
  return text
    .split(/(```[\s\S]*?```)/g)
    .map((part, i) => (i % 2 ? part : rewrite(part)))
    .join('');
}

/**
 * Message text is written as chat: a single newline is a line break. Markdown
 * would join those lines, so outside code fences each lone newline becomes a
 * hard break before the text is rendered as markdown.
 */
export function withHardBreaks(text: string): string {
  return outsideFences(text, (part) => part.replace(/([^\n])\n(?!\n)/g, '$1  \n'));
}

/** A line that is only a Flowpad email kind: hub emails sent before 2026-12 printed it in their text. */
const EMAIL_KIND_LINE = /^notification\.email(?:\.[a-z_]+)+[ \t]*\n?/gm;
const LABELLED_ADDRESS = /^([^\n:[\]]{1,60}):[ \t]+(https?:\/\/[^\s<>()]+)[ \t]*$/gm;

/**
 * A line that is only `Label: <long web address>` (a plain-text email's `Open: https://…`) reads
 * as a link named by its label, so a long tracked address never shows as text. A short address
 * stays as written.
 */
export function labelLinks(text: string): string {
  const label = (line: string, name: string, url: string) => (url.length > LONG_ADDRESS ? `[${name}](${url})` : line);
  return outsideFences(text, (part) => part.replace(EMAIL_KIND_LINE, '').replace(LABELLED_ADDRESS, label));
}

/** One plain line for a preview: markdown marks dropped, a link reads as its label. */
export function markdownToPlain(text: string): string {
  return text
    .replace(/\[([^\]]*)\]\([^)]*\)/g, '$1')
    .replace(/(\*\*|__)(.+?)\1/g, '$2')
    .replace(/`([^`]*)`/g, '$1')
    .replace(/\s+/g, ' ')
    .trim();
}

/** Two messages read as one group: same sender, a few minutes apart. */
export const GROUP_WINDOW_MS = 5 * 60 * 1000;

export function continuesGroup(
  prev: { sender_id?: string | null; at: number } | null,
  cur: { sender_id?: string | null; at: number },
): boolean {
  return (
    !!prev &&
    !!cur.sender_id &&
    prev.sender_id === cur.sender_id &&
    cur.at >= prev.at &&
    cur.at - prev.at <= GROUP_WINDOW_MS
  );
}
