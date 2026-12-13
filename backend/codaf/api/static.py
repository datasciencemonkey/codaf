"""Auto-registered FastAPI router serving the built frontend/dist SPA under strict CSP."""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import FileResponse, HTMLResponse

router = APIRouter(tags=["frontend"])

_DEFAULT_DIST = Path(__file__).resolve().parents[3] / "frontend" / "dist"


def _dist_dir(request: Request) -> Path:
    custom = getattr(request.app.state, "frontend_dist_dir", None)
    return Path(custom) if custom is not None else _DEFAULT_DIST


@router.get("/favicon.ico", include_in_schema=False)
async def favicon() -> Response:
    return Response(status_code=204)


@router.get("/", response_model=None)
async def serve_spa_index(request: Request) -> FileResponse | HTMLResponse:
    dist = _dist_dir(request)
    index_file = dist / "index.html"
    if not index_file.exists():
        return HTMLResponse(
            "<!doctype html><html><body><h1>CoDAF Control Plane</h1>"
            "<p>Run <code>cd frontend && npm run build</code> to build SPA assets.</p>"
            "</body></html>",
            status_code=200,
        )
    return FileResponse(index_file, media_type="text/html")


@router.get("/assets/{asset_path:path}")
async def serve_spa_asset(asset_path: str, request: Request) -> FileResponse:
    dist = _dist_dir(request).resolve()
    assets_root = (dist / "assets").resolve()
    target = (assets_root / asset_path).resolve()
    if not str(target).startswith(str(assets_root) + "/") or not target.is_file():
        raise HTTPException(status_code=404, detail="Asset not found")
    return FileResponse(target)
