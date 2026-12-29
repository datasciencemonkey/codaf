---
name: validation-built-on
description: What to listen for and what to have shown when a partner's product runs on Databricks as its core platform.
---

# Built on Databricks

Databricks is [the core data and AI platform of the product, not a system it connects to](https://isvpartners.databricks.com/docs/built-on/getting-started#technical-requirements). If the product does its main work elsewhere and connects to the customer's Databricks, it is a Connected product.

Each line has the checklist item and its page. Use only the lines that fit this product, and never read them out.

## In the video

**As a customer**

- `built_on.demo` [page](https://isvpartners.databricks.com/docs/built-on/getting-started#required-assets-for-validation): a walkthrough of the platform: its architecture and what a customer sees.
- `built_on.auth.users` [page](https://isvpartners.databricks.com/docs/built-on/getting-started#technical-requirements): a person signs in with single sign-on or OAuth, and lands with the right customer.
- `built_on.deployment.app_login` [page](https://isvpartners.databricks.com/docs/built-on/deployment#partner-hosted-databricks-app): customers get in through the product, not through the partner's workspace. If they use Databricks directly, there is an exception to explain.
- `built_on.genie.attribution` [page](https://isvpartners.databricks.com/docs/built-on/getting-started#technical-requirements): a Genie answer with its "Explore in Genie" link, or with "Powered by Genie" and a link to its source.
- `built_on.genie.branding` [page](https://isvpartners.databricks.com/docs/built-on/getting-started#technical-requirements): the name "Databricks Genie" with its logo, wherever the product mentions it.
- `built_on.genie_mcp` [page](https://isvpartners.databricks.com/docs/built-on/getting-started#technical-requirements): the agent answers a question through the Genie MCP.

**Behind it, in Databricks**

- `built_on.core_platform` [page](https://isvpartners.databricks.com/docs/built-on/getting-started#technical-requirements): what runs on Databricks, such as pipelines, warehouses, models and apps. Calls to Foundation Model APIs alone are not this.
- `built_on.tenant_isolation` [page](https://isvpartners.databricks.com/docs/built-on/tenant-isolation): how customers are kept apart, and one customer who cannot see another's data. The patterns: shared tables, or a schema, catalog, workspace or account for each customer. A mix is normal.
- `built_on.unity_catalog` [page](https://isvpartners.databricks.com/docs/built-on/getting-started#technical-requirements): production data as managed tables in Unity Catalog, with its access rules.
- `built_on.cost_tags` [page](https://isvpartners.databricks.com/docs/built-on/getting-started#technical-requirements): tags on the Databricks resources, or a cost report split by customer.

## In the diagram

- `built_on.diagram` [page](https://isvpartners.databricks.com/docs/built-on/getting-started#required-assets-for-validation): the product, Databricks, how they connect, and how each side signs in.
- `built_on.diagram.elements` [page](https://isvpartners.databricks.com/docs/built-on/getting-started#your-architecture-diagram-should-clearly-show): the nine things to draw:
  1. where it is deployed
  2. how each customer is isolated
  3. how customers get in
  4. the Databricks products in use
  5. sign-in, for people and for the backend
  6. how data comes in, is stored, is processed and goes out
  7. the AI parts, and where they run
  8. everything outside Databricks, such as other databases or model providers
  9. which product this is about, if there are several
- `built_on.deployment_model` [page](https://isvpartners.databricks.com/docs/built-on/deployment): who hosts it, the partner or the customer, and whether it is a cloud app or a Databricks App.
- `built_on.auth.backend` [page](https://isvpartners.databricks.com/docs/built-on/getting-started#technical-requirements): the backend signs in as a service principal with OAuth. Workload identity federation needs no stored secret.
- `built_on.consumption_split` [page](https://isvpartners.databricks.com/docs/built-on/getting-started#technical-requirements): the product's Databricks use, apart from the company's own use.

## Not visible in a video

- `built_on.auth.no_pat` [page](https://isvpartners.databricks.com/docs/built-on/getting-started#technical-requirements): no personal access tokens anywhere. A security document or the code shows it.
- `built_on.deployment.portable` [page](https://isvpartners.databricks.com/docs/built-on/deployment#support-for-multiple-deployment-models): what would change if the product moved from the partner's account to a customer's, or back.
- `built_on.workspace_details` [page](https://isvpartners.databricks.com/docs/built-on/getting-started#required-assets-for-validation): account and workspace IDs, ready for the partner engineer.
- `built_on.program` [page](https://isvpartners.databricks.com/docs/built-on/getting-started#process): the partner's own word that they signed up and applied.
- `built_on.review` [page](https://isvpartners.databricks.com/docs/built-on/getting-started#process): later, by Databricks. Nothing to ask.

## Our own advice (not from a Databricks page)

**Words that hint at a question.** A hint is a reason to ask, not an answer.

- `uses_genie`: "Genie", "ask your data", "natural language questions", "text to SQL"
- `is_agent`: "agent", "copilot", "assistant", "chat that does things for you"

**Questions that settle several:**

- "Take one customer from sign-up to their first result. What happens, and where does it run?" This gives the sign-in, the isolation and the data flow.
- "Who hosts it, and who pays the Databricks bill?" This gives the deployment, the cost split and the separate accounts.
- "How does your backend connect, and where is that secret kept?"

**A good order for the video:** the product as a customer sees it first, then the same data in Databricks. Two test customers side by side show the isolation in a minute. Stay under 15 minutes.

**Easy to forget:** the second customer who sees nothing, the tags, and in the diagram the parts outside Databricks.

**The account and workspace IDs** go to the partner engineer. Do not ask for them in the chat.

**For building questions:** load `telemetry-attribution`, `u2m`, `python-sdk` or `rest-api` of the Partner AI Dev-Kit.
