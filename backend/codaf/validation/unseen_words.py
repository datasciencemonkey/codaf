"""The words of the list "We did not see these in your demo" (#567). Only text: what is on the list
is decided in ``record.unseen``. The checklist files stay as they are.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

# The line for each item: what a yes to it says. It names each part of the item's question, because
# a yes that says less would earn points for what nobody confirmed. By title, or by id where one
# title stands for two questions: when a new checklist version changes a title, the line is that
# title until somebody looks at it here. The page for Databricks quotes the whole line under
# "Claims"; its summary cuts an answer at 160 characters.
PLAIN_WORDS: Final[Mapping[str, str]] = {
    # More than one partner type
    "A recorded demo":
        "Your recording shows the product working with Databricks from start to finish",
    "An architecture diagram":
        "Your diagram shows your product, Databricks, how they connect and how each side signs in",
    "Genie answers show where they came from":
        "Every Genie answer keeps its Explore in Genie footer and link, or says Powered by Genie "
        "and links to the Genie Space it came from",
    "Named Databricks Genie, with the logo":
        "The product and its documents call it Databricks Genie, show the Genie logo and say "
        "Powered by Genie",
    # By id: only a Connected product is asked for Powered by Genie and for its documents
    "built_on.genie.branding":
        "The product calls it Databricks Genie and shows the Genie logo",
    "Agents use the Genie MCP":
        "Your agent uses Databricks through the Genie MCP server",
    # Connected
    "SQL connections carry your User-Agent":
        "Every SQL connection to Databricks carries the names of your company and this product "
        "(User-Agent)",
    "API, SDK, job and CLI calls carry your User-Agent":
        "Every Databricks API, SDK, job and command line call carries the names of your company "
        "and this product (User-Agent)",
    "Lakebase connections carry your name":
        "Every Lakebase connection carries the names of your company and this product "
        "(application name or User-Agent)",
    "Your User-Agent has the required form":
        "The User-Agent it sends has the form partner_product/version, with an underscore and a "
        "version",
    "The product sets the User-Agent, not the customer":
        "Your product sets its User-Agent itself, and never asks the customer to",
    "An embedded product keeps its own User-Agent":
        "When one partner's product is embedded in another's platform, requests to Databricks keep "
        "or add the embedded product's User-Agent",
    "People sign in with OAuth":
        "A person connects to Databricks with OAuth, using the authorization code flow with PKCE, "
        "or token federation",
    "Unattended work signs in with OAuth":
        "When no person is signed in, it connects with OAuth as a service principal",
    "Tokens are kept safe":
        "Stores tokens securely, refreshes them, keeps them out of logs, lets them be revoked, "
        "and has a clear way to disconnect",
    "Works through Unity Catalog names and permissions":
        "Reaches data as catalog.schema.table through Unity Catalog, so the customer's own "
        "permissions apply",
    "Works without admin rights":
        "Works for a user who is not an admin, and your documents list the least permissions to "
        "grant",
    "Stages files in Unity Catalog volumes":
        "Puts files on their way in or out in a Unity Catalog volume by default",
    "Writes to managed tables by default":
        "Writes to tables that Unity Catalog manages (managed tables) by default",
    "Reads and publishes metadata in Unity Catalog":
        "Reads schemas, tags and lineage from Unity Catalog, and publishes its own there",
    "Metadata use follows the Acceptable Use Policy":
        "Uses table names, tags and other metadata only as the Databricks Acceptable Use Policy "
        "allows",
    "Loads data in files or streams, not row by row":
        "Loads data from files or streams by default, and never with one INSERT for each row",
    "A connector named Databricks":
        "Databricks is a named choice of its own in your list of connectors or data sources, and "
        "is set up from there",
    "A separate connector named Lakebase":
        "Lakebase is a named choice of its own in your list of connectors, apart from PostgreSQL "
        "and Databricks",
    "Uses Lakebase the supported way":
        "Signs in to Lakebase with OAuth and no manual step, and uses only the supported APIs and "
        "connectors",
    "Links in Genie answers still work":
        "Shows the links that come with a Genie answer, and people can open them",
    "Genie One runs as the signed-in person":
        "Each Genie One request uses the OAuth token of the signed-in person, not a service "
        "principal",
    "A guided setup":
        "Guides the customer step by step from the start to a working Databricks connection",
    "Only public Databricks APIs":
        "Calls only Databricks APIs that are publicly documented",
    "Written setup documents":
        "Your documents cover what is needed first, the Databricks permissions, the sign-in types "
        "you support, and the setup steps for each type",
    "Lakebase setup documents":
        "Your documents say how to set up Lakebase, whether it must be created first, and which "
        "access method your product uses",
    "The current Databricks JDBC driver":
        "Ships the open-source Databricks JDBC driver, version 3 or later, and sets "
        "UseThriftClient=0 itself",
    "Iceberg access through Unity Catalog":
        "Uses managed Iceberg tables through the Iceberg REST Catalog of Unity Catalog, with "
        "OAuth, and with credential vending where its client supports it",
    "The guardrail answers in time, over OAuth":
        "Your guardrail accepts OAuth client credentials, and answers ALLOW, DENY or ASK in under "
        "five seconds",
    "The guardrail works in a workspace":
        "Your guardrail is attached as a policy in a Databricks workspace, and blocks a request "
        "there with a reason",
    "BI queries run on SQL warehouses":
        "Queries SQL warehouses, pushes filters down to them, waits while one starts, and your "
        "documents recommend serverless ones",
    "Python runs on serverless compute":
        "Runs your users' Python on serverless compute through Databricks Connect or the Jobs "
        "API, and never through the Command Execution API",
    "Metric views keep their meaning":
        "Reads the metadata of metric views, keeps their data types, and queries measures with "
        "the MEASURE function",
    "Transforms data inside Databricks":
        "Runs all of its transformations inside Databricks",
    "Reads from SQL warehouses to deliver data":
        "Reads the data it delivers through a SQL warehouse or governed open APIs, and your "
        "documents recommend serverless warehouses",
    "Runs jobs through the public API":
        "Starts and follows work in Databricks through the REST API, an SDK or the command line",
    "Reads metadata the supported way":
        "Reads metadata with driver calls, SHOW, DESCRIBE or the information schema first, and "
        "with the REST API only after those",
    "Uses system tables and checks quality in Databricks":
        "Reads cost and job data from system tables, and runs data quality checks inside "
        "Databricks",
    "Security policies live in Unity Catalog":
        "Writes its policies to Unity Catalog, with governed tags, and leaves enforcing them to "
        "Unity Catalog",
    "Encrypts and tokenizes inside Databricks":
        "Encrypts or tokenizes data inside Databricks, works on serverless SQL warehouses, and "
        "uses governed tags",
    # Built On
    "The diagram shows every required element":
        "Your diagram shows the deployment, how customers are isolated and how they get in, the "
        "Databricks products, how users and the backend sign in, the data flow, AI parts, parts "
        "outside Databricks, and which product it covers",
    "Databricks is the core of the product":
        "Databricks is the core data and AI platform of the product, which uses more of it than "
        "Foundation Model APIs",
    "A clear deployment model":
        "It is clear who hosts the product, and whether it is a cloud app or a Databricks App",
    "Customers use the app, not your workspace":
        "Customers sign in to your product, not to a workspace in your Databricks account",
    "The product can move between hosting models":
        "The product can move between your hosting and a customer's without being re-engineered",
    "Each customer is isolated":
        "Each customer is isolated by account, workspace, catalog, schema or row-level rules, "
        "enforced in Databricks",
    "Unity Catalog governs all production data":
        "All production data is in Unity Catalog, in managed tables, with access control, lineage "
        "and audit",
    "The backend uses service principals with OAuth":
        "The backend signs in to Databricks with OAuth as a service principal, not as a person",
    "People sign in with single sign-on or OAuth":
        "End users sign in through single sign-on, or with OAuth as themselves",
    "No personal access tokens":
        "Uses no personal access tokens anywhere",
    "Costs can be split by customer":
        "Databricks resources have tags, so that costs can be split by customer",
    "Product use is apart from your own use":
        "What the product uses in Databricks is kept apart from what your own teams use",
    "Your Databricks accounts and workspaces":
        "Your Databricks account and workspace IDs are ready to share with Databricks",
    "Joined the Built On program":
        "You signed up for the Built on Databricks program and applied for the review",
    # OpenSharing
    "You can create shares and recipients":
        "You hold CREATE SHARE and CREATE RECIPIENT on the metastore",
    "A test share with a sample table":
        "You made a share for the validation, with at least one table in it",
    "The Databricks validation recipient":
        "You made a recipient with the identifier that Databricks gives for the validation",
    "Read-only access for the recipient":
        "That recipient has SELECT, and nothing more, on the validation share",
    "A guided setup in your product":
        "Your product has a working, guided setup for sharing, not a mockup",
    "Follows the sharing patterns":
        "Follows a sharing pattern that Databricks documents, with the sign-in that pattern calls "
        "for",
    # This and "Test the live listing" are done after the send, so nobody could say yes to the title
    "Remove the test objects afterwards":
        "You will remove the validation share and the recipient once Databricks has confirmed "
        "them",
    # MCP
    "An MCP server over HTTP with OAuth":
        "Your MCP server is reached over HTTP, with OAuth sign-in",
    "Connected in a workspace":
        "Your MCP server is registered as an MCP connection in a Databricks workspace",
    "Tools work in AI Playground":
        "Your server's tools can be called in AI Playground, and return results",
    "Works with a model hosted by Databricks":
        "A model hosted by Databricks calls your server's tools and uses the results",
    "A short description":
        "You have a description of your server in at most 160 characters",
    "A list of the tools, with the planned ones":
        "You have a list of every tool with a description of each, which also names the planned "
        "tools or says there are none",
    "Why customers will use it":
        "You have a text on what customers gain from your server together with Databricks, with "
        "the main use cases",
    "The listing's name and description":
        "Your listing has a name under 100 characters, a detailed description and at most five "
        "categories",
    "A link to the documentation":
        "You have documentation that explains how to use your MCP server",
    "A public privacy policy":
        "Your privacy policy opens without signing in",
    "Registered as a Databricks Data Partner":
        "Your company is registered as a Databricks Data Partner",
    "Test the live listing":
        "You will install the listing once it is published, and check that its tools work",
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
