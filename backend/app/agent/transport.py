from contextlib import asynccontextmanager
from collections.abc import AsyncIterator
from functools import lru_cache
import ssl
import os
from urllib.parse import urlsplit
import anyio
import certifi
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


@lru_cache(maxsize=1)
def mcp_tls_context() -> ssl.SSLContext:
    # Same CA bundle as HTTPX with trust_env=False. Share trust configuration only.
    return ssl.create_default_context(cafile=certifi.where())


@asynccontextmanager
async def connect(token: str) -> AsyncIterator[ClientSession]:
    url = os.getenv("GENIE_MCP_URL","http://127.0.0.1:8010/mcp")
    dest = urlsplit(url)
    if dest.path != "/mcp" or dest.username or dest.query or dest.fragment or not (
        dest.scheme == "https" or dest.scheme == "http" and dest.hostname in {"127.0.0.1","localhost","::1"}
    ):
        raise ValueError("invalid MCP endpoint")
    context = await anyio.to_thread.run_sync(mcp_tls_context)
    async with httpx.AsyncClient(verify=context, headers={"Authorization":"Bearer "+token}, trust_env=False,
                                 follow_redirects=False, timeout=float(os.getenv("GENIE_MCP_TIMEOUT","10"))) as client:
        async with streamable_http_client(url, http_client=client) as (reader, writer, _):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                yield session
