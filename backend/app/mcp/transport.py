import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
import logging
import os
from pathlib import Path
from uuid import UUID

import anyio
from dotenv import load_dotenv
from fastapi import FastAPI
from mcp.server.streamable_http_manager import StreamableHTTPSessionManager
from mcp.server.transport_security import TransportSecuritySettings
from sqlalchemy.orm import Session
from starlette.datastructures import Headers
from starlette.responses import Response
from starlette.types import Receive, Scope, Send

from backend.app.agent.transport import mcp_tls_context
from backend.app.auth.security import token_owner
from backend.app.db.session import engine
from backend.app.core.deployment import production_setup
from backend.app.mcp.tools import server


def allowlist(key: str, default: str) -> list[str]:
    return [entry.strip() for entry in os.getenv(key, default).split(",") if entry.strip()]


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    load_dotenv(Path(__file__).resolve().parents[3] / ".env")
    production_setup()
    # SDK debug traces can serialize tool arguments and results.
    logging.getLogger("mcp").setLevel(logging.WARNING)
    settings = TransportSecuritySettings(
        allowed_hosts=allowlist("MCP_ALLOWED_HOSTS", "localhost:8010,127.0.0.1:8010"),
        allowed_origins=allowlist("MCP_ALLOWED_ORIGINS", "http://localhost:8010,http://127.0.0.1:8010"),
    )
    limit = int(os.getenv("GENIE_MAX_ACTIVE_TURNS", "24"))
    if not 1 <= limit <= 100:
        raise ValueError("GENIE_MAX_ACTIVE_TURNS must be between 1 and 100")
    app.state.genie_slots = asyncio.Semaphore(limit)
    await anyio.to_thread.run_sync(mcp_tls_context)
    manager = StreamableHTTPSessionManager(server, stateless=True, json_response=True,
                                           security_settings=settings)
    async with manager.run():
        app.state.mcp_manager = manager
        yield


def authenticate(token: str) -> UUID | None:
    with Session(engine()) as db:
        return token_owner(db, token)


class AuthenticatedMCP:
    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        credentials = Headers(scope=scope).getlist("authorization")
        scheme, _, token = credentials[0].partition(" ") if len(credentials) == 1 else ("", "", "")
        owner = None
        if scheme.lower() == "bearer" and len(token) == 43:
            owner = await anyio.to_thread.run_sync(authenticate, token)
        if owner is None:
            await Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})(scope, receive, send)
            return
        scoped = dict(scope, twiggy_owner=owner,
                      headers=[(k, v) for k, v in scope["headers"] if k.lower() != b"authorization"])
        await scope["app"].state.mcp_manager.handle_request(scoped, receive, send)
