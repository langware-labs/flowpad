import { apiOrigin } from '../_shared/api';
import base from '../general/playwright.config';

process.env.API_URL ||= apiOrigin();

export default {
  ...base,
  use: { ...base.use, baseURL: `http://localhost:${process.env.VITE_PORT || '4098'}` },
};
