# Twiggy Genie

Phase 2C adds transactional carts, single-use confirmations and simulated orders. See the [checkout API and PowerShell examples](docs/checkout.md). Phase 2B adds authenticated catalogue search and menus. See [catalogue contracts](docs/catalogue.md) and the local [Swagger UI](http://127.0.0.1:8010/docs). Phase 2A provides FastAPI accounts, profiles, evaluation tokens and a PostgreSQL catalog. Read [accounts and API examples](docs/accounts.md), [architecture](ARCHITECTURE.md) and the [dataset audit](docs/dataset.md).

## Local setup in PowerShell

Run from the repository root with Python 3.12 and Docker Desktop running Linux containers. The setup creates credentials only on first use. Existing environments can set DATABASE_URL to a postgresql+psycopg URL or configure POSTGRES_* variables. Process environment values take precedence over .env.

```powershell
if (!(Test-Path .venv)) { py -3.12 -m venv .venv }
$python = ".\.venv\Scripts\python.exe"
& $python -m pip install -r backend/requirements.txt
if (!(Test-Path .env)) {
    $password = & $python -c "import secrets; print(secrets.token_urlsafe(32))"
    @("POSTGRES_USER=twiggy","POSTGRES_PASSWORD=$password","POSTGRES_DB=twiggy","POSTGRES_PORT=15432") | Set-Content -Encoding ascii .env
}
docker compose up -d --wait
& $python -m alembic upgrade head
& $python -m scripts.seed
& $python -m pytest -q
& $python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8010
```

GET / returns the application name and GET /health returns process liveness. Use Ctrl+C to stop the API and `docker compose stop` to pause PostgreSQL with its volume retained. The pytest integration fixture launches a separate postgres:17 container on an ephemeral localhost port with temporary storage and fresh credentials, migrates it and removes it after testing.

## Obtain the dataset

Download the official Twiggy Genie v1 ZIP from your AccioJob Round 2 challenge materials into the project root. The supplied archive and its extracted contents are excluded by Git. Verify the supplied release and extract once on a fresh checkout:

```powershell
$archive = Get-Item .\1797832421911-twiggy_genie_v1.zip
if ((Get-FileHash $archive.FullName).Hash -ne "C05D33D4D9099778D618B759B38C6C995690047E83B50CB12BA56AD35CE5C68F") { throw "Unexpected v1 archive" }
Expand-Archive -LiteralPath $archive.FullName -DestinationPath data
.\.venv\Scripts\python.exe scripts/validate_dataset.py
```

The validator checks all six source files. Its strict mode reports the documented v1 warnings with exit code 1. Re-running the seed refreshes catalog values by original ID.



## Authenticated MCP (Phase 3)

Use Streamable HTTP at `http://127.0.0.1:8010/mcp`. Obtain a bearer from POST /api/eval/token and send it on each request. The [MCP connection guide](docs/mcp.md) includes PowerShell commands, official Inspector setup, all 13 tool schemas and examples, the acknowledgement exchange and deployment settings.
