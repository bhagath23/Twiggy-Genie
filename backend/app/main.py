from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from backend.app.api.checkout import router as checkout_router
from backend.app.services.cart import CommerceError
from backend.app.api.accounts import router

from backend.app.api.catalogue import router as catalogue_router
from backend.app.services.catalogue import UnknownRestaurant

from backend.app.mcp.transport import AuthenticatedMCP, lifespan

app = FastAPI(title="Twiggy Genie", redoc_url=None, lifespan=lifespan)
app.add_route("/mcp", AuthenticatedMCP(), methods=["GET", "POST", "DELETE"])


app.include_router(router)
app.include_router(checkout_router)
app.include_router(catalogue_router)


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
def health() -> dict[str, str]:
    return {"status": "ok"}





