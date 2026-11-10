import base from '../general/playwright.config';

export default { ...base, expect: { timeout: 20_000 } };
