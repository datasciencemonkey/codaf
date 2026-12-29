"""The words of the list "We did not see these in your demo" (#567). Only text: what is on the list
is decided in ``record.unseen``. The checklist files stay as they are.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

# For a title that only a specialist understands, or that nobody can say yes to. By title: when a
# new checklist version changes a title, the line is that title until somebody looks at it here.
# The page for Databricks shows 160 characters of an answer, and one line has to fit into that.
PLAIN_WORDS: Final[Mapping[str, str]] = {
    # More than one partner type
    "A recorded demo":
        "Your recording shows the product working with Databricks from start to finish",
    "An architecture diagram":
        "Your diagram shows your product, Databricks, how they connect and how each side "
        "signs in",
    "Named Databricks Genie, with the logo":
        "Calls it Databricks Genie and shows the Genie logo",
    "Agents use the Genie MCP":
        "Your agent reaches Databricks through the Genie MCP server",
    # Connected
    "SQL connections carry your User-Agent":
        "SQL connections tell Databricks which product they come from (User-Agent)",
    "API, SDK, job and CLI calls carry your User-Agent":
        "API, SDK, job and command line calls tell Databricks which product they come from "
        "(User-Agent)",
    "Lakebase connections carry your name":
        "Lakebase connections tell Databricks which product they come from",
    "Your User-Agent has the required form":
        "The name it gives Databricks has the form partner_product/version (User-Agent)",
    "The product sets the User-Agent, not the customer":
        "Your product names itself in each request, and no customer has to type that name "
        "(User-Agent)",
    "An embedded product keeps its own User-Agent":
        "Inside another partner's platform, requests still carry your product's name "
        "(User-Agent)",
    "Unattended work signs in with OAuth":
        "When no person is signed in, it connects with OAuth as a service principal",
    "Works through Unity Catalog names and permissions":
        "Reaches data through Unity Catalog, so the customer's own permissions apply",
    "Stages files in Unity Catalog volumes":
        "Puts files that wait to be loaded in a Unity Catalog volume by default",
    "Writes to managed tables by default":
        "Writes to tables that Unity Catalog manages (managed tables) by default",
    "Reads and publishes metadata in Unity Catalog":
        "Reads table structure, tags and lineage from Unity Catalog, and writes its own there",
    "Metadata use follows the Acceptable Use Policy":
        "Uses table names, tags and other metadata only as the Databricks Acceptable Use "
        "Policy allows",
    "A connector named Databricks":
        "Databricks is a choice of its own in your list of connectors",
    "A separate connector named Lakebase":
        "Lakebase is a choice of its own in your list of connectors",
    "Uses Lakebase the supported way":
        "Signs in to Lakebase with OAuth and no manual step, and uses only supported APIs and "
        "connectors",
    "A guided setup":
        "Guides the customer step by step to a working Databricks connection",
    "Only public Databricks APIs":
        "Calls only Databricks APIs that are publicly documented",
    "Written setup documents":
        "Your setup documents cover what is needed first, permissions, sign-in and each step",
    "Lakebase setup documents":
        "Your documents say how to set up Lakebase and how your product reads it",
    "The current Databricks JDBC driver":
        "Ships the open-source Databricks JDBC driver, version 3 or later, in its default "
        "mode",
    "Iceberg access through Unity Catalog":
        "Opens managed Iceberg tables through Unity Catalog, with OAuth",
    "The guardrail answers in time, over OAuth":
        "Your guardrail accepts OAuth and answers in under five seconds",
    "The guardrail works in a workspace":
        "Your guardrail blocks a request in a Databricks workspace, and says why",
    "BI queries run on SQL warehouses":
        "Dashboards and reports run their queries on Databricks SQL warehouses",
    "Python runs on serverless compute":
        "Your users' Python code runs on Databricks serverless compute",
    "Metric views keep their meaning":
        "Uses measures as they are defined in Databricks metric views",
    "Reads from SQL warehouses to deliver data":
        "Reads the data that it sends to other tools through a SQL warehouse or a governed "
        "open API",
    "Runs jobs through the public API":
        "Starts and follows Databricks jobs through the public API, an SDK or the command "
        "line",
    "Reads metadata the supported way":
        "Reads table details with driver calls, SHOW, DESCRIBE or the information schema "
        "first",
    "Uses system tables and checks quality in Databricks":
        "Reads cost and job history from system tables, and runs data quality checks inside "
        "Databricks",
    "Security policies live in Unity Catalog":
        "Writes its security policies to Unity Catalog, and leaves enforcing them to it",
    "Encrypts and tokenizes inside Databricks":
        "Encrypts data, or replaces it with tokens, inside Databricks",
    # Built On
    "The diagram shows every required element":
        "Your diagram shows hosting, customers, sign-in, data flow, Databricks and AI parts, "
        "and what is outside",
    "A clear deployment model":
        "It is clear who hosts the product, and whether it is a cloud app or a Databricks App",
    "The product can move between hosting models":
        "The product can move between your hosting and a customer's without being rebuilt",
    "Each customer is isolated":
        "Rules in Databricks keep each customer's data apart from the others",
    "Unity Catalog governs all production data":
        "All production data is in Unity Catalog, in managed tables, with access control and "
        "audit",
    "The backend uses service principals with OAuth":
        "The backend signs in to Databricks with OAuth as a service principal, not as a "
        "person",
    "No personal access tokens":
        "Uses no personal access tokens anywhere",
    "Costs can be split by customer":
        "Databricks resources have tags, so that costs can be split by customer",
    "Product use is apart from your own use":
        "What the product uses in Databricks is kept apart from what your own teams use",
    "Your Databricks accounts and workspaces":
        "Your Databricks account and workspace IDs are ready to share with Databricks",
    # OpenSharing
    "The Databricks validation recipient":
        "You added Databricks as a recipient, with its validation identifier",
    "Read-only access for the recipient":
        "Databricks, as that recipient, can read the test share and nothing more",
    "A guided setup in your product":
        "Your product has a working, guided setup for sharing",
    "Follows the sharing patterns":
        "Shares data in a way that Databricks documents, with the sign-in for that way",
    # This and "Test the live listing" are done after the send, so nobody could say yes to the title
    "Remove the test objects afterwards":
        "You will remove the test share and the recipient once Databricks has tested them",
    # MCP
    "An MCP server over HTTP with OAuth":
        "Your MCP server is reached over HTTP, with OAuth sign-in",
    "Connected in a workspace":
        "Your MCP server is connected in a Databricks workspace",
    "Tools work in AI Playground":
        "Your server's tools work in AI Playground in Databricks",
    "Works with a model hosted by Databricks":
        "A model hosted by Databricks can use your server's tools",
    "A short description":
        "You have a description of your server in at most 160 characters",
    "A list of the tools, with the planned ones":
        "You have a list that describes every tool, and names the planned ones or says there "
        "are none",
    "Why customers will use it":
        "You have a text on why customers will use it, with the main use cases",
    "The listing's name and description":
        "Your listing has a name under 100 characters, a detailed description and at most "
        "five categories",
    "A link to the documentation":
        "You have documentation on how to use your MCP server",
    "A public privacy policy":
        "Your privacy policy opens without signing in",
    "Test the live listing":
        "You will test the live listing once it is published",
}
# What a line stands under when the list is long, for about six lines at most. By item id
HEADINGS: Final[Mapping[str, str]] = {item_id: heading for heading, ids in {
    "How it signs in and connects": """
        connected.oauth.u2m connected.oauth.m2m connected.oauth.token_care
        connected.uc.least_privilege connected.genie_mcp.per_user connected.guided_setup
        connected.named_connector connected.named_connector.lakebase connected.lakebase.access
        connected.jdbc.driver""",
    "How Databricks knows your product": """
        connected.telemetry.sql connected.telemetry.api connected.telemetry.lakebase
        connected.telemetry.format connected.telemetry.set_by_product
        connected.telemetry.embedded""",
    "What it does with data": """
        connected.uc.namespace connected.uc.staging connected.uc.managed_tables
        connected.uc.metadata connected.uc.acceptable_use connected.ingest.bulk
        connected.iceberg.catalog""",
    "Genie, AI agents and guardrails": """
        connected.genie.attribution connected.genie.links connected.genie.branding
        connected.genie_mcp connected.guardrail.contract connected.guardrail.workspace""",
    "Reports, jobs and moving data": """
        connected.bi.warehouse connected.bi.python connected.bi.metric_views
        connected.transform.in_place connected.reverse_etl.warehouse connected.orchestrate.api""",
    "Governance and monitoring": """
        connected.catalog.metadata connected.observability.system_tables
        connected.security.policies connected.privacy.in_place""",
    "Recording, diagram and documents": """
        connected.demo connected.diagram connected.docs connected.docs.lakebase
        connected.public_apis""",
    "How it is hosted": """
        built_on.core_platform built_on.deployment_model built_on.deployment.app_login
        built_on.deployment.portable built_on.cost_tags built_on.consumption_split""",
    "Signing in and protecting data": """
        built_on.tenant_isolation built_on.unity_catalog built_on.auth.backend
        built_on.auth.users built_on.auth.no_pat""",
    "Genie and AI agents": """
        built_on.genie.attribution built_on.genie.branding built_on.genie_mcp""",
    "Recording, diagram and program": """
        built_on.demo built_on.diagram built_on.diagram.elements built_on.workspace_details
        built_on.program""",
    "Your test share": """
        delta_sharing.privileges delta_sharing.test_share delta_sharing.recipient
        delta_sharing.grant delta_sharing.cleanup""",
    "Your product": """
        delta_sharing.demo delta_sharing.diagram delta_sharing.guided_setup
        delta_sharing.patterns""",
    "Your server at work": """
        mcpm.demo mcpm.diagram mcpm.server_auth mcpm.connection mcpm.playground
        mcpm.hosted_model""",
    "Your texts and documentation": """
        mcpm.short_description mcpm.tools_list mcpm.value mcpm.listing.basics
        mcpm.listing.documentation""",
    "You and your listing": """
        mcpm.listing.privacy mcpm.partner mcpm.listing.install""",
}.items() for item_id in ids.split()}
