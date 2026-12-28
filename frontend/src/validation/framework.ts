import type { PartnerType } from "../api/validations";

/**
 * What the partner is measured against (#449). It is told, and nobody is asked to agree. The agent
 * says the same, from `backend/codaf/validation/agent_state.py`: change both, a test compares them.
 * True for each type by Databricks' public review page, and never that a checklist covers it all.
 */
export const FRAMEWORK = "Partner Well Architected Framework (PWAF)";
export const FRAMEWORK_PAGE = "https://isvpartners.databricks.com/docs/intro/intro";
export const REVIEWS_PAGE = "https://isvpartners.databricks.com/docs/intro/partner-well-architected-reviews";
/** The framework's own page does not name these two reviews; the page about the reviews does. */
export const NEEDS_REVIEWS_PAGE: Readonly<Partial<Record<PartnerType, string>>> = {
  mcpm: "How Databricks reviews MCP servers",
  delta_sharing: "How Databricks reviews data sharing",
};

const REVIEWED_AGAINST: Readonly<Record<PartnerType, string>> = {
  connected_isv: `Databricks reviews your product against the ${FRAMEWORK}, so your product should follow it. This checklist covers the main public requirements for connected products, not the whole framework. Databricks makes the decision.`,
  built_on: `Databricks reviews your product against the ${FRAMEWORK}, so your product should follow it. This checklist covers the main public requirements for products built on Databricks, not the whole framework. Databricks makes the decision.`,
  mcpm: `Databricks reviews your MCP server against the ${FRAMEWORK}, so your MCP server should follow it. This checklist covers the main public requirements for MCP servers in the Marketplace, not the whole framework. Databricks makes the decision.`,
  delta_sharing: `Databricks tests your share before you can list it in the Marketplace. That test is part of its reviews against the ${FRAMEWORK}, so your share should follow it. If sharing is built into your product, your product should too. This checklist covers the main public steps for data sharing, not the whole framework. Databricks makes the decision.`,
};
const ANY_TYPE = `Databricks reviews what partners build against the ${FRAMEWORK}, so yours should follow it. Each partner type has a checklist here. It covers the main public requirements, not the whole framework. Databricks makes the decision.`;

export const reviewedAgainst = (type: PartnerType | null) => (type ? REVIEWED_AGAINST[type] : ANY_TYPE);
