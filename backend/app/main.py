from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from backend.app.api.accounts import router

app = FastAPI(title="Twiggy Genie", docs_url=None, redoc_url=None, openapi_url=None)


app.include_router(router)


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

