from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from .. import mcp_http, mcp_panel
from ..config import settings
from ..db import get_db
from ..security import api_key_owner, bearer_token
from .clients import local_today

router = APIRouter(tags=["mcp"])


@router.post("/mcp", include_in_schema=False)
async def mcp(request: Request, db: AsyncSession = Depends(get_db)):
    token = bearer_token(request)
    found = await api_key_owner(db, token) if token else None
    if found is None:
        raise HTTPException(401, "Send an API key: Authorization: Bearer duo_…", headers={"WWW-Authenticate": "Bearer"})
    key, user = found
    run = {
        "PANEL_API": settings.internal_api_url,
        "PANEL_KEY": token,
        "PANEL_TODAY": (await local_today(db, user)).isoformat(),
        "actions": [],
        "tools": mcp_panel.tools_for_api_key(key.scope),
    }
    return await mcp_http.respond(request, run)


@router.get("/mcp", include_in_schema=False)
async def mcp_stream():
    return Response(status_code=405)
