/** Unicode right-to-left character range (Hebrew, Arabic, presentation forms) — zero-dependency leaf module. */
export const RTL = String.raw`\u0590-\u08ff\ufb1d-\ufdff\ufe70-\ufeff`;
export const HAS_RTL = new RegExp(`[${RTL}]`);
