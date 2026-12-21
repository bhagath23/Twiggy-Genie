from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from backend.app.api.accounts import router

from backend.app.api.catalogue import router as catalogue_router
from backend.app.services.catalogue import UnknownRestaurant

app = FastAPI(title="Twiggy Genie", redoc_url=None)


app.include_router(router)
app.include_router(catalogue_router)


@app.exception_handler(UnknownRestaurant)
async def unknown_restaurant(request: Request, exc: UnknownRestaurant) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": "Unknown restaurant"})


@app.exception_handler(RequestValidationError)
async def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
    # Validation inputs can contain passwords or private profile data.
    return JSONResponse(status_code=422, content={"detail": "Invalid request fields"})


@app.get("/")
def root() -> dict[str, str]:
    return {"name": "Twiggy Genie"}


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


