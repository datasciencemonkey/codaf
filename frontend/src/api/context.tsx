import { createContext, useContext, type ReactNode } from "react";
import { createHttpApi, type PartyFactApi } from "./client";

/** The live API, built on the real network; the default when no provider is mounted. */
export const liveApi: PartyFactApi = createHttpApi();

const ApiContext = createContext<PartyFactApi>(liveApi);

/** Puts an API under a subtree: the Floor on a fake scenario, or a test's own fake. */
export function ApiProvider({ api, children }: { api: PartyFactApi; children: ReactNode }) {
  return <ApiContext.Provider value={api}>{children}</ApiContext.Provider>;
}

/** The API this component reads through. Every state hook takes it from here. */
export function useApi(): PartyFactApi {
  return useContext(ApiContext);
}
