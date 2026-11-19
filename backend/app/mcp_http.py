import asyncio
import json

from fastapi import Request
from fastapi.responses import JSONResponse, Response

from . import mcp_panel

PARSE_ERROR = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "parse error"}}


async def respond(request: Request, run: dict) -> Response:
    try:
        message = json.loads(await request.body())
    except ValueError:
        return JSONResponse(PARSE_ERROR, 400)
    batch = message if isinstance(message, list) else [message]

    def handle_batch() -> list[dict]:
        token = mcp_panel.RUN.set(run)
        try:
            return [reply for item in batch if isinstance(item, dict) and (reply := mcp_panel.handle(item)) is not None]
        finally:
            mcp_panel.RUN.reset(token)

    replies = await asyncio.to_thread(handle_batch)
    if not replies:
        return Response(status_code=202)
    return JSONResponse(replies if isinstance(message, list) else replies[0])
