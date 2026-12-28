import { lazyPart } from "./floor/lazyPart";

/**
 * The one file that knows both parts of the app (#394): the validation screens every partner gets,
 * and the developer screens. The developer screens are a chunk of their own, asked for only when
 * the server says developer mode is on and the owner chose that view, so a partner's browser never
 * downloads them. Keep `import()` here: a plain import would put them in every partner's page.
 * The backend's half is `backend/codaf/editions.py`; `boundary.test.ts` holds the rule.
 */
export { ValidationHome } from "./validation/ValidationHome";

export const developerView = lazyPart(() => import("./floor/DeveloperView").then((m) => m.DeveloperView));
