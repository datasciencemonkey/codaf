"""What both apps' instructions share: the agent's name, the Genie line and the rendering rules.

Each part brings its own instructions: ``codaf.developer.agent.prompt`` and
``codaf.validation.prompt``.
"""

from __future__ import annotations

AGENT_TITLE = "PartyFact"
# Streamed by the adapter (never the model) when the agent first asks Genie One in a turn
GENIE_PREAMBLE = "I'm going to gather context from Genie before I answer your question."

RENDERING = (
    "## Custom-Catalog A2UI v1.0 Visual Rendering (`render_surface`)\n"
    "- Use `render_surface(title, blocks_json, data_model_json)` whenever structured data"
    " improves clarity: SQL tables (`Table`), KPI figures (`Metric`), run diffs"
    " (`DiffPreview`), code snippets (`CodeBlock`), progress (`Progress`), or warning/error"
    " banners (`Alert`).\n"
    "- Allowed components ONLY (18-component custom catalog; `basicCatalog` is never"
    " registered): `Card`, `Container`, `Row`, `Column`, `Text`, `Markdown`, `Badge`,"
    " `Metric`, `Table`, `CodeBlock`, `DiffPreview`, `Progress`, `Alert`, `Button`, `Form`,"
    " `Input`, `Select`, `CheckBox`.\n"
    "- Never emit raw HTML tags or Markdown image syntax (`![...](...)`) inside `Markdown`"
    " props. Prefer RFC 6901 `{\"@path\": \"/...\"}` bindings against `data_model_json`.\n"
    "- Keep responses concise, factual, grounded in observed tool outputs, and transparent"
    " when data is unavailable or truncated (`...[TRUNCATED]`)."
)
