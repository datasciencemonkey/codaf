---
name: validation-connected-isv
description: What to listen for and what to have shown when a partner's product connects to a customer's Databricks.
---

# Connected product

The product runs on its own and [integrates with a customer's Databricks](https://isvpartners.databricks.com/docs/intro/partner-well-architected-reviews). If Databricks is what it runs on, it is Built on Databricks.

Each line has the checklist item and its page. Use only the lines that fit this product, and never read them out. The app asks every partner type for a video and a diagram; this type's page does not list them.

## In the video: connect it

- `connected.demo` [page](https://isvpartners.databricks.com/docs/isv-partners/integration-requirements): connect the product to Databricks, then use it.
- `connected.guided_setup` [page](https://isvpartners.databricks.com/docs/isv-partners/integration-requirements): the whole setup, first screen to working connection.
- `connected.named_connector` [page](https://isvpartners.databricks.com/docs/isv-partners/integration-requirements#named-connector): Databricks by name in the connector list, not a generic JDBC, ODBC or API entry.
- `connected.named_connector.lakebase` [page](https://isvpartners.databricks.com/docs/isv-partners/lakehouse-patterns/oltp#named-connector): Lakebase as its own entry, apart from PostgreSQL.
- `connected.oauth.u2m` [page](https://isvpartners.databricks.com/docs/isv-partners/integration-requirements#oauth): a person signs in through the browser with OAuth.
- `connected.oauth.m2m` [page](https://isvpartners.databricks.com/docs/isv-partners/integration-requirements#client-credentials-flow): a connection as service principal, by federation or client credentials.
- `connected.oauth.token_care` [page](https://isvpartners.databricks.com/docs/isv-partners/integration-requirements#security-recommendations): how a customer disconnects; also ask where tokens live.
- `connected.telemetry.set_by_product` [page](https://isvpartners.databricks.com/docs/isv-partners/telemetry-attribution#format-guidelines): no setup field asks the customer for a User-Agent.

## In the video: use it on data

- `connected.uc.namespace` [page](https://isvpartners.databricks.com/docs/isv-partners/integration-requirements#mandatory-practices): catalog.schema.table names, and a user without access being refused.
- `connected.uc.least_privilege` [page](https://isvpartners.databricks.com/docs/isv-partners/integration-requirements#mandatory-practices): a user who is not an admin at work.
- `connected.uc.staging` [page](https://isvpartners.databricks.com/docs/isv-partners/integration-requirements#mandatory-practices): staged files in a Unity Catalog volume.
- `connected.uc.managed_tables` [page](https://isvpartners.databricks.com/docs/isv-partners/integration-requirements#mandatory-practices): a new table, and in Databricks that it is managed.
- `connected.uc.metadata` [page](https://isvpartners.databricks.com/docs/isv-partners/integration-requirements#mandatory-practices): what it reads from Unity Catalog and writes back, such as tags or lineage.
- `connected.lakebase.access` [page](https://isvpartners.databricks.com/docs/isv-partners/lakehouse-patterns/oltp#integration-requirements): Lakebase connected with OAuth, no manual step.
- `connected.iceberg.catalog` [page](https://isvpartners.databricks.com/docs/isv-partners/lakehouse-patterns/iceberg#integration-requirements): a managed Iceberg table through the Iceberg REST Catalog.

## In the video: what it is for

- `connected.genie.attribution` [page](https://isvpartners.databricks.com/docs/isv-partners/integration-requirements#genie-attribution): an answer with "Explore in Genie", or "Powered by Genie" and its source.
- `connected.genie.links` [page](https://isvpartners.databricks.com/docs/isv-partners/integration-requirements#genie-attribution): a link inside an answer, opened.
- `connected.genie.branding` [page](https://isvpartners.databricks.com/docs/isv-partners/integration-requirements#genie-attribution): the name "Databricks Genie" with its logo.
- `connected.genie_mcp` [page](https://isvpartners.databricks.com/docs/isv-partners/integration-requirements#mcp-integration): the agent answers through the Genie MCP.
- `connected.genie_mcp.per_user` [page](https://isvpartners.databricks.com/docs/isv-partners/integration-requirements#mcp-integration): with Genie One: two people with different access get different answers.
- `connected.bi.warehouse` [page](https://isvpartners.databricks.com/docs/isv-partners/product-categories/bi#requirements-sql): a query on a SQL warehouse, and waiting while one starts.
- `connected.bi.metric_views` [page](https://isvpartners.databricks.com/docs/isv-partners/product-categories/bi#requirements-semantics): a metric view with its measures.
- `connected.transform.in_place` [page](https://isvpartners.databricks.com/docs/isv-partners/product-categories/data-engineering#requirements-transform): a transformation running inside Databricks.
- `connected.reverse_etl.warehouse` [page](https://isvpartners.databricks.com/docs/isv-partners/product-categories/data-engineering#requirements-retl): the query that reads the data to deliver.
- `connected.orchestrate.api` [page](https://isvpartners.databricks.com/docs/isv-partners/product-categories/data-engineering#requirements-orch): a job started from the product, and its result.
- `connected.guardrail.contract` [page](https://isvpartners.databricks.com/docs/isv-partners/product-categories/ai/external-guardrail-validation#step-3-test-the-endpoint-directly): allowed and denied requests, with timing.
- `connected.guardrail.workspace` [page](https://isvpartners.databricks.com/docs/isv-partners/product-categories/ai/external-guardrail-validation#step-4-test-end-to-end-in-a-workspace): a request blocked in AI Playground, in Enforce mode.
- `connected.security.policies` [page](https://isvpartners.databricks.com/docs/isv-partners/product-categories/governance#requirements-security): one policy, in the product and in Unity Catalog.
- `connected.privacy.in_place` [page](https://isvpartners.databricks.com/docs/isv-partners/product-categories/governance#requirements-privacy): data protected on a serverless SQL warehouse.

## In the diagram

- `connected.diagram` [page](https://isvpartners.databricks.com/docs/isv-partners/integration-requirements): the product, Databricks, what goes between them, and how each side signs in.

## Not visible in a video

- `connected.telemetry.sql` [page](https://isvpartners.databricks.com/docs/isv-partners/integration-requirements#telemetry): the User-Agent on SQL connections.
- `connected.telemetry.api` [page](https://isvpartners.databricks.com/docs/isv-partners/integration-requirements#telemetry): the same on API, SDK, job and CLI calls.
- `connected.telemetry.lakebase` [page](https://isvpartners.databricks.com/docs/isv-partners/lakehouse-patterns/oltp#integration-requirements): the application name on Lakebase connections.
- `connected.telemetry.format` [page](https://isvpartners.databricks.com/docs/isv-partners/telemetry-attribution#user-agent-format): partner_product/version. Ask for the exact text.
- `connected.telemetry.embedded` [page](https://isvpartners.databricks.com/docs/isv-partners/telemetry-attribution/embedded-oem#requirements): the embedded product's name survives the host platform.
- `connected.ingest.bulk` [page](https://isvpartners.databricks.com/docs/isv-partners/lakehouse-patterns/data-ingest#not-eligible-for-validation): loading by files or streams, not row by row.
- `connected.jdbc.driver` [page](https://isvpartners.databricks.com/docs/isv-partners/integration-patterns#jdbc): driver version, and UseThriftClient=0 set by the product.
- `connected.bi.python` [page](https://isvpartners.databricks.com/docs/isv-partners/product-categories/bi#python-code-execution): Databricks Connect or Jobs API, on serverless.
- `connected.catalog.metadata` [page](https://isvpartners.databricks.com/docs/isv-partners/product-categories/governance#requirements-catalog): driver calls, SHOW, DESCRIBE or information schema before REST.
- `connected.observability.system_tables` [page](https://isvpartners.databricks.com/docs/isv-partners/product-categories/governance#requirements-obs): cost and job data from system tables.
- `connected.public_apis` [page](https://isvpartners.databricks.com/docs/isv-partners/integration-requirements): which Databricks APIs it calls.
- `connected.docs` [page](https://isvpartners.databricks.com/docs/isv-partners/integration-requirements#documentation): the setup guide; a PDF is fine.
- `connected.docs.lakebase` [page](https://isvpartners.databricks.com/docs/isv-partners/lakehouse-patterns/oltp#integration-requirements): its Lakebase part.
- `connected.uc.acceptable_use` [page](https://isvpartners.databricks.com/docs/isv-partners/integration-requirements#mandatory-practices): the partner's own confirmation.
- `connected.review` [page](https://isvpartners.databricks.com/docs/intro/partner-well-architected-reviews): later, by Databricks.

## Our own advice (not from a Databricks page)

**Words that hint at a question.** A hint is a reason to ask, not an answer.

- `uses_sql`: "queries", "warehouse", "ODBC"
- `uses_api`: "REST", "SDK", "CLI"
- `uses_jdbc`: "JDBC", "Java driver"
- `uses_lakebase`: "Lakebase", "Postgres in Databricks"
- `uses_iceberg`: "Iceberg", "open tables"
- `is_embedded`: "OEM", "white label", "powered by"
- `has_users`: "users log in", "SSO"
- `runs_unattended`: "nightly", "every hour", "service account"
- `touches_data`: "tables", "their data"
- `writes_data`: "load", "ingest", "sync into"
- `stages_files`: "landing zone", "upload", "S3 bucket"
- `has_connector_list`: "pick a source", "connector gallery"
- `uses_genie`: "Genie", "ask your data"
- `is_agent`: "copilot", "assistant"
- `uses_genie_one`: "Genie One", "ask anything"
- `is_guardrail`: "prompt injection", "block prompts"
- `is_bi`: "dashboards", "reports"
- `runs_python`: "notebooks", "Python code"
- `uses_metric_views`: "metric views", "semantic layer"
- `is_transform`: "dbt", "clean", "model"
- `is_reverse_etl`: "activate", "push to Salesforce"
- `is_orchestrator`: "trigger jobs", "workflows"
- `is_catalog`: "lineage", "glossary"
- `is_observability`: "cost", "data quality", "alerts"
- `is_data_security`: "masking", "access policies"
- `is_data_privacy`: "tokenize", "encrypt"

**Questions that settle several:**

- "What happens from the moment a customer connects?"
- "Who does it connect as, and when?"
- "Where does the data go, and what happens to it there?"

**Order:** connect, use on data, main purpose; under 15 minutes. **Easy to forget:** the non-admin user, disconnecting.
**Building it:** load `telemetry-attribution`, `u2m` or `adding-databricks-connector`.
