"""Serve the local B7 frontend without adding a Node runtime dependency."""
from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

router = APIRouter(tags=["frontend"])

WEB_ROOT = (Path(__file__).resolve().parents[1] / "web").resolve()


def _web_file(relative: str) -> Path:
    candidate = (WEB_ROOT / relative).resolve()
    try:
        candidate.relative_to(WEB_ROOT)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="frontend_asset_not_found") from exc
    if not candidate.is_file():
        raise HTTPException(status_code=404, detail="frontend_asset_not_found")
    return candidate


def _response(path: Path) -> FileResponse:
    return FileResponse(path, headers={"Cache-Control": "no-store"})


@router.get("/ui", include_in_schema=False)
@router.get("/ui/", include_in_schema=False)
async def frontend_index() -> FileResponse:
    return _response(_web_file("index.html"))


@router.get("/ui/{path:path}", include_in_schema=False)
async def frontend_asset(path: str) -> FileResponse:
    return _response(_web_file(path))
