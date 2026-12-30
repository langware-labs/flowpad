/** `google_chat` → `Google Chat`: a machine identifier as a title. Separators become spaces; each word caps. */
export function humanizeType(s: string): string {
  return s
    .replace(/[-_]/g, ' ')
    .replace(/\b\w/g, (c) => c.toUpperCase())
    .trim();
}
