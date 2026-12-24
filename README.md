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

## Phase 4 — Genie

The conversation API uses LangGraph and Gemini function calling to interpret food requests. It forwards the authenticated bearer to the real MCP endpoint. Set GEMINI_API_KEY, GENIE_MODEL and a persistent GENIE_STATE_KEY before using the agent. Apply the conversations migration with the existing Alembic upgrade command. See the [agent API and configuration](docs/agent.md), [PowerShell walkthrough](docs/walkthrough.md), [AI usage log](AI_USAGE.md) and [engineering failure log](docs/engineering-failures.md).

## Phase 5 — web app

Start the backend on port 8010 using the setup above. The frontend requires a working Gemini configuration for natural-language ordering. In a second PowerShell window run:

```powershell
Set-Location frontend
npm ci
npm run dev
```

Open http://127.0.0.1:5185 and create an account. Review your city, diet, allergens and budget in Profile before ordering. Orders and delivery tracking are simulated. Use Chat to build or edit your cart, review the current preview, then explicitly confirm or reject it. A higher-budget checkout prompts for a separate approval. Orders shows history, tracking and cancellation while eligible.

The frontend can be built for Vercel using frontend as its root, npm run build as its build command and dist as its output directory. Set VITE_API_URL to the public HTTPS API base **including /api**, and set WEB_ALLOWED_ORIGINS on the backend to the exact frontend origin. Separate multiple origins with commas. Restart the backend after changing origins and rebuild after changing VITE_API_URL. Keep all private credentials on the backend.

Run npm run build for TypeScript and production bundling. With Chrome installed, the frontend and backend running, and Gemini available, npm run test:ui exercises registration, ordering, multi-turn edits and tracking through the UI. This creates a dedicated account and simulated orders in the configured local database.

## Bonus features — Phases A–C

- **Recommendations** use the time of day in India and available city weather from Open-Meteo to suggest eligible catalogue dishes. If weather is unavailable, time-based recommendations remain available.
- **Hinglish chat** supports food requests and checkout responses. Genie can explain a recommendation and retain the dish for “add that.” Checkout still requires explicit approval.
- **Browser voice controls** support editable dictation in `en-IN` and `hi-IN`, plus optional spoken replies. Review and send the transcript yourself. Microphone permission, dictation and playback still need manual verification in Chrome and Edge.

The release owner reported **133/133 backend tests passing in 74.77 seconds** and a **successful frontend production build in 2.11 seconds**. These features require no schema migration or new API key. Enable outbound HTTPS to `api.open-meteo.com` for live weather, or set `WEATHER_ENABLED=false` to use time alone.

## Phase 6A — live evaluation

With Docker, the official private dataset and a working Gemini key and model in .env, run from the repository root:

```powershell
.\.venv\Scripts\python -m evals.run --output evals/local.jsonl
.\.venv\Scripts\python -m evals.report evals/local.jsonl
```

Use --ids 2 8 to select cases. Resume with the same output path and model. Use a new output path for a new comparison. See [evaluation method and evidence](evals/README.md).

## Phase 6B — load and reliability

Run `python -m evals.load` to test 10, 25 and 50 concurrent users against disposable PostgreSQL. The default workload makes no Gemini calls. See [performance results and reproduction](docs/performance.md) for the measured limits and opt-in live provider command.

## Phase 6D — provider reliability

Gemini is primary. To enable Groq fallback, configure GENIE_FALLBACK_PROVIDER=groq and GROQ_API_KEY on the backend. See [provider settings, failure policy and smoke tests](docs/agent.md#phase-6d-provider-reliability).

## Phase 7A — deployment readiness

See the [production deployment runbook](docs/deployment.md) for Vercel, Render or Railway, TLS-enabled PostgreSQL, persistent secrets, migrations and private seeding. No cloud deployment is included.
