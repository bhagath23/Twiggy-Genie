import os
import re
from pathlib import Path
from dotenv import dotenv_values
from fastapi.middleware.cors import CORSMiddleware
from fastapi import FastAPI, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from sqlalchemy.exc import OperationalError, TimeoutError as PoolTimeout

from backend.app.api.agent import router as agent_router
from backend.app.api.checkout import router as checkout_router
from backend.app.services.cart import CommerceError
from backend.app.api.accounts import router

from backend.app.api.catalogue import router as catalogue_router
from backend.app.api.suggestions import router as suggestions_router
from backend.app.services.catalogue import UnknownRestaurant

from backend.app.auth.security import DB
from backend.app.db.readiness import schema_ready
from backend.app.mcp.transport import AuthenticatedMCP, lifespan

app = FastAPI(title="Twiggy Genie", redoc_url=None, lifespan=lifespan)
origins = os.getenv("WEB_ALLOWED_ORIGINS") or dotenv_values(Path(__file__).resolve().parents[2] / ".env").get("WEB_ALLOWED_ORIGINS") or "http://localhost:5185,http://127.0.0.1:5185"
app.add_middleware(CORSMiddleware, allow_origins=[s.strip() for s in origins.split(",") if s.strip() and s.strip() != "*"],
                   allow_methods=["GET", "POST", "PATCH", "PUT", "DELETE"], allow_headers=["Authorization", "Content-Type"])
app.add_route("/mcp", AuthenticatedMCP(), methods=["GET", "POST", "DELETE"])


app.include_router(router)
app.include_router(checkout_router)
app.include_router(agent_router)
app.include_router(catalogue_router)
app.include_router(suggestions_router)


@app.exception_handler(PoolTimeout)
@app.exception_handler(OperationalError)
async def database_unavailable(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse(status_code=503, content={"code": "DATABASE_UNAVAILABLE"},
                        headers={"Retry-After": "1"})


@app.exception_handler(CommerceError)
async def commerce_error(request: Request, exc: CommerceError) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content={"code": exc.code})



@app.exception_handler(UnknownRestaurant)
async def unknown_restaurant(request: Request, exc: UnknownRestaurant) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": "Unknown restaurant"})


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
    # Validation inputs can contain passwords or private profile data.
    if any(err["loc"] == ("body", "quantity") for err in exc.errors()):
        return JSONResponse(status_code=422, content={"code": "INVALID_QUANTITY", "detail": "Quantity must be an integer from 1 to 99"})
    return JSONResponse(status_code=422, content={"detail": "Invalid request fields"})


@app.get("/")
def root() -> dict[str, str]:
    return {"name": "Twiggy Genie"}


@app.get("/health")
def health(response: Response) -> dict[str, str]:
    revision = os.getenv("RENDER_GIT_COMMIT", "")
    if re.fullmatch(r"[0-9a-f]{40}", revision):
        response.headers["X-Commit-SHA"] = revision
    response.headers["Cache-Control"] = "no-store"
    return {"status": "ok"}

@app.get("/ready")
def ready(db: DB) -> JSONResponse:
    available = schema_ready(db)
    return JSONResponse(status_code=200 if available else 503,
                        content={"status":"ready" if available else "unavailable"},
                        headers={"Cache-Control":"no-store"})
