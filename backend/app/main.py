from fastapi import FastAPI

app = FastAPI(title="Twiggy Genie", docs_url=None, redoc_url=None, openapi_url=None)


@app.get("/")
def root() -> dict[str, str]:
    return {"name": "Twiggy Genie"}


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}
