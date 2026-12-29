"""Made-up product descriptions for the interview's tests (#568), as a partner would type them.

Written before the rule that they test. Each has the noes in it: the fact and the sentence.
"""

from __future__ import annotations

GENIE, LAKEBASE, SQL, JDBC = "uses_genie", "uses_lakebase", "uses_sql", "uses_jdbc"
BI, PYTHON, ICEBERG, JOBS = "is_bi", "runs_python", "uses_iceberg", "is_orchestrator"
STAGE, API, AGENT, GUARD = "stages_files", "uses_api", "is_agent", "is_guardrail"

Described = tuple[str, tuple[tuple[str, str], ...]]

ORDINARY: tuple[Described, ...] = (
    ("Acme Sync is an ETL tool for finance teams. We don't use Genie. It loads CRM data into Delta"
     " tables every hour. The connection uses OAuth.",
     ((GENIE, "We don't use Genie"),)),
    ("We load Salesforce data into Unity Catalog. It runs every night. We don't use Lakebase."
     " We have no dashboards.",
     ((LAKEBASE, "We don't use Lakebase"), (BI, "We have no dashboards"))),
    ("Acme Sync moves order data from shops into Databricks. We never use Genie. We connect with"
     " a service principal. Data lands in managed tables.",
     ((GENIE, "We never use Genie"),)),
    ("Our product reads tables over SQL and writes the results back. There is no Genie. We don't"
     " run any jobs. We call the SQL warehouse directly.",
     ((GENIE, "There is no Genie"), (JOBS, "We don't run any jobs"))),
    ("We don't use JDBC. Acme Sync connects with the Python connector. It reads three tables and"
     " sends them to the ERP system.",
     ((JDBC, "We don't use JDBC"),)),
    ("Acme Sync is a data quality tool. It checks tables every hour and writes the results to a"
     " schema of its own. We don't use Genie. We don't use Lakebase. The app calls the REST API.",
     ((GENIE, "We don't use Genie"), (LAKEBASE, "We don't use Lakebase"))),
    ("We sync product data from our catalog to Databricks. Users sign in with OAuth. We never use"
     " Lakebase. The data goes into one schema for each shop.",
     ((LAKEBASE, "We never use Lakebase"),)),
    ("Acme Sync loads sensor data. It is not a guardrail. It writes about two million rows an"
     " hour. We use COPY INTO.",
     ((GUARD, "It is not a guardrail"),)),
    ("Our tool encrypts columns before they reach Databricks. We don't use Genie. We don't use"
     " Iceberg. We store the keys in our own vault.",
     ((GENIE, "We don't use Genie"), (ICEBERG, "We don't use Iceberg"))),
    ("Acme Sync pulls invoices from SAP. We never run Python. It creates one table for each"
     " company code. The tables are managed by Unity Catalog.",
     ((PYTHON, "We never run Python"),)),
    ("We build a connector for HR data. It has no dashboards. It copies employee records every"
     " morning and merges the changes. OAuth is used for the connection.",
     ((BI, "It has no dashboards"),)),
    ("Acme Sync streams click events to Delta. We don't stage files. Events arrive within a"
     " minute. We use the REST API for this.",
     ((STAGE, "We don't stage files"),)),
    ("The product is a planning tool. We read actuals from Databricks and write the plan back. We"
     " don't use Genie, Lakebase or JDBC. The connection goes through a SQL warehouse.",
     ((GENIE, "We don't use Genie, Lakebase or JDBC"),
      (LAKEBASE, "We don't use Genie, Lakebase or JDBC"),
      (JDBC, "We don't use Genie, Lakebase or JDBC"))),
    ("We don't use Genie. We don't use Lakebase. Acme Sync loads marketing data from twelve"
     " sources. It runs on our side and connects with OAuth.",
     ((GENIE, "We don't use Genie"), (LAKEBASE, "We don't use Lakebase"))),
    ("Acme Sync transforms raw tables into clean ones. We run SQL on a serverless warehouse. No"
     " Genie. No dashboards. The transformations are SQL files in a Git repository.",
     ((GENIE, "No Genie"), (BI, "No dashboards"))),
    ("Our app exports segments to ad platforms. It reads from Databricks every hour. It never uses"
     " Lakebase. We don't use Genie. The export takes about ten minutes.",
     ((LAKEBASE, "It never uses Lakebase"), (GENIE, "We don't use Genie"))),
    ("Acme Sync copies ticket data from Jira to Databricks. We don't use Iceberg. We create the"
     " tables with SQL and load them in batches of 50,000 rows.",
     ((ICEBERG, "We don't use Iceberg"),)),
    ("We offer a lineage product. It reads the system tables once a day. It's not an AI agent. We"
     " don't use Lakebase. We keep the graph in our own database.",
     ((AGENT, "It's not an AI agent"), (LAKEBASE, "We don't use Lakebase"))),
    ("Acme Sync sends machine data to Databricks. The data comes from about 400 plants. We don't"
     " use JDBC. We have no Genie integration. It authenticates with a service principal.",
     ((JDBC, "We don't use JDBC"), (GENIE, "We have no Genie integration"))),
    ("Our platform hosts data apps. We don't use Genie. Every app reads its tables over SQL. The"
     " results are cached for ten minutes. We log every query.",
     ((GENIE, "We don't use Genie"),)),
)

WITH_EXCEPTION: tuple[Described, ...] = (
    ("Acme Sync loads CRM data. We don't use Genie. The finance edition has a question box."
     " It runs every hour.", ((GENIE, "We don't use Genie"),)),
    ("We load data every hour. We don't use Genie. It comes with the premium tier.",
     ((GENIE, "We don't use Genie"),)),
    ("Acme Sync is an ETL tool. In the admin view it is switched on. We don't use Genie. It loads"
     " data every hour.", ((GENIE, "We don't use Genie"),)),
    ("We don't use Genie. It loads data every hour. Two of our clients asked for it and got it.",
     ((GENIE, "We don't use Genie"),)),
    ("We don't use Lakebase. It loads data every hour. The session state is in a Postgres"
     " database on Databricks.", ((LAKEBASE, "We don't use Lakebase"),)),
    ("We have no dashboards. It loads data every hour. Each load ends with a page of charts.",
     ((BI, "We have no dashboards"),)),
    ("We don't use Genie. We load data every hour. In Europe we do.",
     ((GENIE, "We don't use Genie"),)),
    ("Acme Sync moves data. We never run Python. It loads files. The cleanup step is a notebook.",
     ((PYTHON, "We never run Python"),)),
    ("We don't run any jobs. It loads data every hour. The nightly load is a Databricks"
     " workflow.", ((JOBS, "We don't run any jobs"),)),
    ("We don't use Genie. It loads CRM data. Actually, the new release has it.",
     ((GENIE, "We don't use Genie"),)),
    ("We don't use Genie. It answers questions about invoices in plain English. We use SQL.",
     ((GENIE, "We don't use Genie"),)),
    ("We don't use Genie. It is a paid extra. We load data every hour.",
     ((GENIE, "We don't use Genie"),)),
    ("We don't use Genie. It runs in the pilot workspace. We load data every hour.",
     ((GENIE, "We don't use Genie"),)),
    ("We don't use Genie. We load data every hour. Admins turn it on in the console.",
     ((GENIE, "We don't use Genie"),)),
    ("We don't use JDBC. It reads tables every hour. The desktop client comes with a driver.",
     ((JDBC, "We don't use JDBC"),)),
    ("We don't stage files. It loads data every hour. Large loads go through a volume first.",
     ((STAGE, "We don't stage files"),)),
    ("We load data every hour. Customers can enable it. We don't use Genie. It reads tables.",
     ((GENIE, "We don't use Genie"),)),
    ("We don't use SQL. It loads data every hour. It sends a few queries to check the counts.",
     ((SQL, "We don't use SQL"),)),
    ("We don't use Genie. It loads data every hour. The analysts have a space for ad hoc work.",
     ((GENIE, "We don't use Genie"),)),
    ("We don't use Lakebase. It reads tables every hour. That changes with the next release.",
     ((LAKEBASE, "We don't use Lakebase"),)),
    ("It's not an AI agent. It loads data every hour. The setup has an assistant that acts for"
     " the user.", ((AGENT, "It's not an AI agent"),)),
    ("We don't use Iceberg. It writes tables every hour. External engines read them through the"
     " Iceberg catalog.", ((ICEBERG, "We don't use Iceberg"),)),
    ("We don't use Genie. It loads data in the background. It loads in the BI view as well.",
     ((GENIE, "We don't use Genie"),)),
    ("We don't use Genie. We load data every hour. We use a room for the finance reports.",
     ((GENIE, "We don't use Genie"),)),
)

# Written after the rule stood. One no each, where the braces are
THE_NO = {
    GENIE: "We don't use Genie",
    LAKEBASE: "We don't use Lakebase",
    SQL: "We don't use SQL",
    JDBC: "We don't use JDBC",
    BI: "We have no dashboards",
    PYTHON: "We never run Python",
    ICEBERG: "We don't use Iceberg",
    JOBS: "We don't run any jobs",
    STAGE: "We don't stage files",
}
MORE_ORDINARY: tuple[tuple[str, str], ...] = (
    (GENIE, "Acme Sync loads payroll data. {}. It writes to Delta tables every night."),
    (LAKEBASE, "We sync stock levels. {}. The data lands in Unity Catalog."),
    (GENIE, "{}. We are a Connected partner. We load data from Oracle."),
    (JDBC, "Our product reads tables. {}. It sends the rows to our own cloud."),
    (BI, "Acme Sync cleans address data. {}. The results go to a Delta table."),
    (GENIE, "{}. The product reads sales data and calculates prices. It writes the prices back."),
    (PYTHON, "We load data with COPY INTO. {}. Files come from S3."),
    (ICEBERG, "Acme Sync replicates Postgres to Databricks. {}. Changes arrive within seconds."),
    (GENIE, "Our service creates invoices from usage data. {}. It reads the usage"
     " tables once a day."),
    (LAKEBASE, "{}. It connects through the SQL connector and reads two views."),
    (JOBS, "The tool compares schemas. {}. It calls the Unity Catalog API."),
    (GENIE, "{}. We don't use Lakebase. The app encrypts all columns with customer keys."),
    (GENIE, "We move files from an FTP server to a volume. {}. We authenticate with OAuth."),
    (BI, "{}. Our pipeline loads tables, checks them and logs the result."),
    (GENIE, "Acme Sync is a CDC tool. {}. It captures changes and merges them into Delta."),
    (GENIE, "Acme Sync loads data. {}. People sign in with OAuth."),
    (JDBC, "{}. We use the Databricks SQL connector for Python."),
    (GENIE, "{}. Each record is encrypted before the load."),
    (LAKEBASE, "We are a reverse ETL product. {}. We read tables and push the rows to Salesforce."),
    (GENIE, "The integration has two parts. {}. The first part loads data, the second"
     " part checks the counts."),
)
MORE_WITH_EXCEPTION: tuple[tuple[str, str], ...] = (
    (GENIE, "{}. It writes a summary for finance."),
    (GENIE, "{}. It creates a short text per invoice."),
    (GENIE, "{}. We use the SQL helper in the reports."),
    (GENIE, "{}. It runs once the switch is set."),
    (GENIE, "{}. The app calls the model behind the reports."),
    (GENIE, "{}. We load data. Finance is the exception."),
    (GENIE, "{}. The data comes from there."),
    (GENIE, "{}. It checks invoices in plain German."),
    (GENIE, "{}. Results come from the finance room."),
    (GENIE, "It loads data. Finance has one. {}."),
    (GENIE, "We have it in the BI view. {}."),
    (GENIE, "The board got one last week. {}."),
    (LAKEBASE, "{}. The app stores its state in a managed database."),
    (LAKEBASE, "{}. We keep the sessions in a Databricks database."),
    (BI, "{}. The app creates a page of numbers per load."),
    (BI, "{}. We create them for the board."),
    (BI, "{}. It sends a weekly overview with graphs."),
    (PYTHON, "{}. We run scripts on a cluster."),
    (JOBS, "{}. It starts them every night."),
    (JOBS, "{}. We call them through the API."),
    (JOBS, "{}. The pipeline runs in Databricks every night."),
    (STAGE, "{}. We write parquet first."),
    (SQL, "{}. The app reads tables with a query."),
    (GENIE, "{}. It loads data. Same goes for the finance group."),
    (GENIE, "{}. We use SQL in version 2. It loads data."),
    (GENIE, "{}. Data goes to the finance people who ask."),
    (GENIE, "{}. We update it in May."),
    (GENIE, "{}. It keeps the last ten prompts."),
    (GENIE, "{}. The connection is needed for the finance view."),
    (GENIE, "{}. The app uses one in Europe."),
    (GENIE, "{}. The app uses the same as the workspace."),
    (GENIE, "{}. The app is used by finance with the rooms."),
    (GENIE, "{}. We load data, and finance has more."),
    (GENIE, "{}. We load data and the reports page talks to you."),
    (GENIE, "{}. Data in the finance view is explained in words."),
    (GENIE, "{}. It sends data to the model that explains it."),
    (GENIE, "{}. We are a team that has one."),
    (GENIE, "{}. It connects to the finance room."),
    (GENIE, "{}. We store data. Marketing is not included in that."),
    (BI, "{}. The results are written to a page per region."),
    (BI, "{}. The results go to a screen for the board."),
    (JOBS, "{}. It calls the run API every night."),
    (JOBS, "{}. It calls the Databricks API to run the load."),
    (JDBC, "{}. The desktop tool connects through the bridge."),
    (JDBC, "{}. Our tool connects over ODBC with the driver."),
    (LAKEBASE, "{}. The app writes its state to Postgres."),
    (LAKEBASE, "{}. The app writes rows to an OLTP store."),
    (PYTHON, "{}. It calls the command API with a script."),
    (PYTHON, "{}. The transformations are UDFs."),
    (STAGE, "{}. Data goes to a bucket first."),
    (ICEBERG, "{}. The tables are read by Trino through the REST catalog."),
    (GENIE, "{}. It reads data... with a few extras."),
    (GENIE, "{}. It loads data (more in the finance view)."),
    (SQL, "{}. The app reads rows with select statements."),
    (GENIE, "{}. It loads data (finance gets a summary)."),
)
