"""Validate cloud configuration without including its values in errors."""
import os
from urllib.parse import urlsplit

from cryptography.fernet import Fernet
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError


def https_origins(value: str, name: str) -> list[str]:
    origins = [origin.strip() for origin in value.split(",") if origin.strip()]
    for origin in origins:
        parts = urlsplit(origin)
        if (parts.scheme != "https" or not parts.hostname or parts.path or parts.query
                or parts.fragment or parts.username or parts.password or "*" in origin):
            raise RuntimeError(f"{name} requires exact HTTPS origins")
    return origins


def production_setup() -> None:
    if os.getenv("TWIGGY_ENV") != "production":
        return

    # Render and Railway terminate HTTPS at the edge. Genie talks to its own
    # listener over loopback unless an explicit HTTPS upstream is configured.
    public_host = os.getenv("RENDER_EXTERNAL_HOSTNAME") or os.getenv("RAILWAY_PUBLIC_DOMAIN")
    loopback = "127.0.0.1:" + os.getenv("PORT", "8010")
    allowed_hosts = {host.strip() for host in os.getenv("MCP_ALLOWED_HOSTS", "").split(",") if host.strip()}
    allowed_hosts.add(loopback)
    if public_host:
        allowed_hosts.add(public_host)
    if not (allowed_hosts - {loopback}) or any("*" in host or "/" in host for host in allowed_hosts):
        raise RuntimeError("Configure exact public MCP hostnames")
    os.environ["MCP_ALLOWED_HOSTS"] = ",".join(sorted(allowed_hosts))
    os.environ.setdefault("GENIE_MCP_URL", f"http://{loopback}/mcp")

    origins = https_origins(os.getenv("WEB_ALLOWED_ORIGINS", ""), "WEB_ALLOWED_ORIGINS")
    if not origins:
        raise RuntimeError("WEB_ALLOWED_ORIGINS is required")
    mcp_origins = https_origins(os.getenv("MCP_ALLOWED_ORIGINS", ",".join(origins)), "MCP_ALLOWED_ORIGINS")
    os.environ["MCP_ALLOWED_ORIGINS"] = ",".join(mcp_origins)
    for name in ("DATABASE_URL", "GENIE_STATE_KEY", "GEMINI_API_KEY"):
        if not os.getenv(name):
            raise RuntimeError(f"{name} is required")
    try:
        url = make_url(os.environ["DATABASE_URL"])
    except ArgumentError:
        raise RuntimeError("DATABASE_URL must be a valid PostgreSQL URL") from None
    sslmode = os.getenv("DB_SSLMODE") or url.query.get("sslmode")
    if sslmode not in {"require", "verify-ca", "verify-full"}:
        raise RuntimeError("Production PostgreSQL requires TLS")
    if os.getenv("GENIE_FALLBACK_PROVIDER") == "groq" and not os.getenv("GROQ_API_KEY"):
        raise RuntimeError("GROQ_API_KEY is required when enabling Groq")
    try:
        Fernet(os.environ["GENIE_STATE_KEY"])
    except ValueError:
        raise RuntimeError("GENIE_STATE_KEY must be a valid Fernet key") from None
