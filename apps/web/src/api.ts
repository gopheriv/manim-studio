import { aiApi } from './api/ai';
import { projectsApi } from './api/projects';
import { rendersApi } from './api/renders';
import { sessionApi } from './api/session';

export { ApiError, browserAccountId, browserWorkspace, setBrowserSession, type BrowserSession } from './api/client';

export const api = {
  ...sessionApi,
  ...projectsApi,
  ...rendersApi,
  ...aiApi,
};
