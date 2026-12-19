"""The Databricks agent skills every worker gets (issue #181, owner direction 2026-12-19).

Vendored flat and pinned under ``skills/databricks/`` from ``databricks/databricks-agent-skills``
(the source of the ``databricks`` Claude Code plugin); pin, licence and re-sync recipe are in
``skills/databricks/VENDORED.md``. Nothing is downloaded at runtime: the app uploads these files
to each Sandbox, whatever the run's track.
"""

from __future__ import annotations

from pathlib import Path

DATABRICKS_SKILLS_ROOT = Path(__file__).resolve().parents[3] / "skills" / "databricks"

ALL_DATABRICKS_SKILLS: tuple[str, ...] = (
    "databricks-ai-functions",
    "databricks-ai-runtime",
    "databricks-aibi-dashboards",
    "databricks-app-design",
    "databricks-apps",
    "databricks-apps-python",
    "databricks-core",
    "databricks-dabs",
    "databricks-data-discovery",
    "databricks-dbsql",
    "databricks-docs",
    "databricks-execution-compute",
    "databricks-genie-agents",
    "databricks-genie-agents-geospatial",
    "databricks-genie-migrate",
    "databricks-iceberg",
    "databricks-jobs",
    "databricks-lakebase",
    "databricks-lakeflow-connect",
    "databricks-lakeflow-connect-saas",
    "databricks-metric-views",
    "databricks-ml-training",
    "databricks-mlflow-evaluation",
    "databricks-mlflow-tracing",
    "databricks-model-serving",
    "databricks-pipelines",
    "databricks-python-sdk",
    "databricks-sandbox",
    "databricks-serverless",
    "databricks-serverless-migration",
    "databricks-serverless-migration-api",
    "databricks-setup-local",
    "databricks-spark-structured-streaming",
    "databricks-synthetic-data-gen",
    "databricks-unity-catalog",
    "databricks-unity-gateway",
    "databricks-unstructured-pdf-generation",
    "databricks-vector-search",
    "databricks-zerobus-ingest",
)
