---
name: validation-first-talk
description: How to find out which of the four partner types fits a product, in the first talk with a partner.
---

# The first talk: which partner type is it?

Let the partner explain the product first: the core idea of the integration, and how it works with Databricks. Most of the time that already says which type it is. Then use the skill of that type.

## The four types

Databricks has [one review for each type](https://isvpartners.databricks.com/docs/intro/partner-well-architected-reviews).

- `connected_isv`, a **Connected product**: the partner's own product [integrates with a customer's Databricks](https://isvpartners.databricks.com/docs/intro/partner-well-architected-reviews). It may be a BI tool, a loader, a catalog, an AI agent or a guardrail.
- `built_on`, **Built on Databricks**: Databricks is [the core data and AI platform the product runs on, not a system it connects to](https://isvpartners.databricks.com/docs/built-on/getting-started#technical-requirements). Calling Foundation Model APIs alone does not make it this type. The partner or [the customer may host it](https://isvpartners.databricks.com/docs/built-on/deployment).
- `delta_sharing`, **Data sharing**: the partner [shares data through OpenSharing](https://isvpartners.databricks.com/docs/data-collaboration/delta-sharing-validation), often to list it in the Marketplace. Sharing may also be built into a product.
- `mcpm`, **MCP server**: the partner has [an MCP server for the Databricks Marketplace](https://isvpartners.databricks.com/docs/data-collaboration/mcp-marketplace-validation). Customers add it, so that their AI in Databricks can use its tools.

## When two seem to fit

- **Connected or Built on?** Is Databricks [the platform the product is built on, or a system it connects to](https://isvpartners.databricks.com/docs/built-on/getting-started#technical-requirements)?
- **An AI agent or an MCP server?** An [agent that uses Databricks for its users](https://isvpartners.databricks.com/docs/isv-partners/integration-requirements#mcp-integration) is Connected. A server whose tools [are called from Databricks](https://isvpartners.databricks.com/docs/data-collaboration/mcp-marketplace-validation#step-1-test-the-mcp-connection) is an MCP server.
- **A guardrail** that Databricks calls to allow or deny a request is Connected, [not a Marketplace listing](https://isvpartners.databricks.com/docs/isv-partners/product-categories/ai/external-guardrail-validation).
- **Several products?** Ask [which product this validation covers](https://isvpartners.databricks.com/docs/built-on/getting-started#your-architecture-diagram-should-clearly-show).

## Our own advice (not from a Databricks page)

**Words partners use**

- Connected: "our customers connect their workspace", "we sync into Databricks", "we query their tables", "connector", "integration"
- Built on: "it all runs on Databricks", "our tenants", "our lakehouse", "customers never see Databricks", "Databricks App"
- Data sharing: "data provider", "we sell data", "Delta Sharing" (the older name of OpenSharing), "data set", "recipients"
- MCP server: "MCP", "tools for Claude or Genie", "our server is on the Marketplace"

**Good questions**, only when the first answer leaves it open:

- "Tell me about it. What is the core idea, and how does it work with Databricks?"
- "Whose Databricks does it use?"
- "What would your product still do without Databricks?" If it still does its main work, it is probably Connected. If nothing is left, Built on.
- "What does a customer get from you?" Listen for a product they log in to, data, or tools for their own AI. If it is a product and data, ask which of the two this validation is for.

**While you talk**

- One question at a time, short, in the partner's own words. Many partners do not know our names for the types, so describe the type and do not ask "are you Connected or Built On?".
- "Built on" in a sentence proves little: people say it about a connector too. The same goes for "partner app", "native" and "AI-powered". Ask whose Databricks it is.
- When they cannot say whose Databricks it is, take the type that fits what they said best, as your suggestion. They check it on the page.
- The partner decides. When they name a type that surprises you, say in one sentence why you ask, and take their answer.
- "Soon", "planned" and "for now" are about another day. Ask what the product does today.
- Do not read lists aloud, and do not name features that nobody mentioned.
