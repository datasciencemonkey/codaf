# Frontend & A2UI Know-How

## A2UI v1.0 (`@a2ui/react`) vs OpenUI (`@openuidev/react-lang`)
- **Decision (2026-12-13):** Use **A2UI v1.0** (`@a2ui/react@0.17.0` + `@a2ui/web_core`, both verified on npm).
- **Why A2UI wins for CoDAF:** A2UI uses structured JSON messages (`version: "1.0"`, `createSurface`, `updateComponents`, `updateDataModel`, `{'@path': '/x'}` JSON Pointer bindings), letting CoDAF's Python backend validate every outbound message against `agent_to_renderer.json` and one canonical custom catalog definition (`shared/a2ui-catalog.json`) before streaming over SSE. OpenUI Lang (`@openuidev/react-lang@1.3.0`) uses a custom line-oriented DSL requiring a parallel Python parser.
- **Verified `@a2ui/react@0.17.0` Mechanics & Mandatory Security Overrides:**
  - `basicCatalog` (`@a2ui/web_core/catalogs/basic/v1`) is opt-in — **NEVER register it** (avoids stock `Image`, `Video`, `AudioPlayer`).
  - Custom catalogs are defined in **Zod** (`ComponentApi<ZodTypeAny>`, `componentId()`/`childList()` markers) and parity-tested against `shared/a2ui-catalog.json`.
  - `openUrl` is a catalog function (`@call: 'openUrl'`) — define CoDAF's own host-allowlisted `openUrl` directly inside the custom catalog (GitHub + configured workspace URL only; reject `mailto:`, `tel:`, `javascript:`, arbitrary hosts).
  - Stock `@a2ui/markdown-it@0.2.5` renders Markdown image syntax as `<img>` (tracking-pixel exfiltration) — provide a custom Markdown renderer with **images completely disabled** and **zero raw HTML**.
  - `@a2ui/react/styles` injects a `<style>` element (and `xterm.js` DOM renderer uses inline styles) — CSP therefore explicitly allows `style-src 'self' 'unsafe-inline'` while locking `script-src 'self'`, `img-src 'self' data:`, `media-src 'none'`, `connect-src 'self' wss:`, `object-src 'none'`, `base-uri 'none'`, `form-action 'self'`, `frame-ancestors 'none'` (verified in Playwright in Issue #8).
