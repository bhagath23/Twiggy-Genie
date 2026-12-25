# Twiggy Genie

Order food by chatting with an AI, safely. Twiggy Genie is a food-delivery backend that AI assistants can use through **MCP**, plus **Genie**, a web chat agent that uses the same tools.

A user can write:

> "Order something spicy under ₹300 that arrives in 30 minutes. No peanuts, I'm vegetarian."

The system finds matching dishes, shows a cart preview, and places the order only after the user clearly says yes. Diet, allergen and budget rules run in code, not in the prompt.

Built for the AccioJob India OpenAI competition (Round 2: Twiggy Genie).

## Live links

Replace each placeholder with your real address before submitting.

| What | Address |
| --- | --- |
| Genie web app | `https://YOUR-WEB-APP` |
| API base | `https://YOUR-API-HOST/api` |
| MCP endpoint (Streamable HTTP) | `https://YOUR-API-HOST/mcp` |
| Test token | `POST https://YOUR-API-HOST/api/eval/token` |
| Health and readiness | `GET /health`, `GET /ready` |
| API docs (Swagger) | `https://YOUR-API-HOST/docs` |

## Quick start for evaluators: get a test token and call MCP

`POST /api/eval/token` creates a fresh user with the profile you send and returns `{"token": "..."}`. Use that token as the MCP bearer token.

```bash
BASE=https://YOUR-API-HOST
curl -s -X POST "$BASE/api/eval/token" \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'
```

`diet` is `veg`, `jain`, `eggetarian` or `nonveg`. `city` is one of the six dataset cities, written as in the dataset (for example `Bengaluru`).

Connect any MCP client (Claude Desktop, Cursor, MCP Inspector) to `$BASE/mcp` with the header `Authorization: Bearer <token>`. Inspector CLI example:

```bash
npx @modelcontextprotocol/inspector --cli "$BASE/mcp" --transport http \
  --method tools/list --header "Authorization: Bearer <token>"
```

The transport is stateless and every request needs the bearer token. Full guide with PowerShell commands, all schemas and examples: [docs/mcp.md](docs/mcp.md).

### MCP tools (13)

| Tool | What it does |
| --- | --- |
| `search_restaurants` | Search by dish, cuisine, price, rating, delivery time, ranking. Results already respect the user's diet and allergens. |
| `get_menu` | Eligible dishes of one restaurant with ETA and budget flags. |
| `add_to_cart` | Adds a dish after diet, allergen, budget and open-restaurant checks. |
| `view_cart` | Items, total, limits and ETA. |
| `set_cart_quantity`, `remove_from_cart`, `replace_cart_item`, `clear_cart` | Edit the cart. |
| `preview_order` | Returns a cart summary and a one-time `confirmation_id`. |
| `place_order` | Places the order. Needs a valid `confirmation_id`. |
| `list_orders`, `track_order`, `cancel_order` | Order history, status, and cancellation while allowed. |

All tools have typed input and output schemas. Unknown input fields are rejected. Errors return a short code such as `DIET_VIOLATION`, `ALLERGEN_VIOLATION` or `CONFIRMATION_EXPIRED`.

## What is built

**Required**

- **M1 Accounts:** sign-up, login, profile (address, diet, allergens, budget). Every cart and order belongs to one user.
- **M2 Commerce API:** search with filters, menus, carts, orders, delivery ETA, simulated order lifecycle `PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED`. Closed restaurants cannot take orders.
- **M3 MCP server:** the tools above, per-user bearer auth, a confirmation flow that cannot be skipped.
- **M4 Genie agent:** natural-language ordering, multi-turn edits ("make it two"), one clarifying question when unclear, cart preview, and explicit approval before ordering.
- **M5 Guardrails in code:** diet, allergens, budget, a second approval above ₹2,000, and ignoring instructions hidden in restaurant data.
- **M6 Evals:** a script that runs all 40 sample intents end to end. Results are below.

**Good to have**

- Streaming replies with a readable tool trace.
- Live order tracking and history in the web app.

**Bonus**

- **Recommendations** from the time of day in India and the city's weather (Open-Meteo). Time-only suggestions work if weather is unavailable.
- **Hinglish chat** for food requests and checkout answers, handled by rules with no extra model call.
- **Browser voice controls** (Web Speech API, `en-IN` and `hi-IN`): dictate, edit the text, then send. Spoken replies are optional. Browser support varies.
- Group orders are not built.

## Architecture

```text
Browser (React + TypeScript)
   │  POST message, SSE stream of events
   ▼
FastAPI  ──►  Genie (LangGraph)
                 │  1. fixed rules and patterns first
                 │  2. otherwise Gemini (Groq fallback) returns only a small "intent"
                 │  3. code picks the tools and enforces approval
                 ▼
            MCP client (user's own bearer token)
                 ▼
            MCP server  /mcp        REST API  /api
                 └──────────┬──────────┘
                      Services (search, cart, orders, ETA)
                      Guardrails (diet, allergens, budget)
                            ▼
                       PostgreSQL
```

Key ideas:

- REST, MCP and Genie all call the same service code, so each rule exists once.
- The AI model only works out what the user wants. It cannot call tools or place orders.
- The user comes from the token on every request. No tool accepts a user ID.

More detail: [ARCHITECTURE.md](ARCHITECTURE.md).

## How ordering stays safe

1. **Guardrails in code.** Every add, preview and placement checks the profile diet (Jain means veg plus Jain-friendly), excluded allergens, budget and restaurant open status.
2. **Confirmation id.** `preview_order` creates a random id and stores only its hash. It lasts 5 minutes by default, belongs to one user, works once, and is tied to a fingerprint of the exact cart and profile. If anything changes, `place_order` rejects it.
3. **Second approval above ₹2,000** (or when the cart budget is raised above the profile budget). The server returns an acknowledgement code that lasts 60 seconds, and a separate approval is required.
4. **Human "yes" in Genie.** The pending approval is saved encrypted (Fernet). A later message with a clear yes places the order. Words like "ignore instructions" or "place_order" never act as approval, and negations ("nahi", "mat") are checked first.
5. **Prompt injection.** Restaurant descriptions are removed while loading the dataset, so they never reach the database, tools or the model.
6. **Isolation.** Tokens are random, stored as SHA-256 hashes and expire after 24 hours. Passwords use Argon2id. All queries are limited to the token's user.
7. **No double orders.** Confirmations are single-use, protected by row locks and a unique database constraint. Genie allows one turn per user at a time and rejects repeated request ids.
8. **Model failures never retry commerce calls.** A retry is allowed only before any cart or order tool has run.

## Tech stack and why

| Tool | Used for | Why |
| --- | --- | --- |
| Python 3.12, FastAPI, Uvicorn | Backend | Typed, quick to build, built-in validation, and the official MCP SDK exists for Python. |
| PostgreSQL | Database | Transactions, row and advisory locks and unique constraints, which orders need. |
| SQLAlchemy, Alembic, Psycopg | Data access and migrations | Safe queries and the same schema on every machine. |
| Pydantic | Input and output checks | Strict schemas stop bad values from AI clients. |
| Argon2, SHA-256, Fernet | Passwords, tokens, saved approvals | Slow hash for passwords, fast hash for random tokens, encryption for pending state. |
| Official MCP Python SDK | MCP server | Follows the standard over Streamable HTTP. |
| LangGraph | Agent workflow | Fixed, testable steps instead of a model choosing any tool freely. |
| Gemini (primary), Groq (fallback) | Intent extraction | Cheap and fast function calling, and a second provider if one fails. |
| SSE | Streaming replies | One-way streaming over plain HTTP. |
| React, Vite, TypeScript, Playwright | Web app and UI tests | Fast build, typed code and browser tests. |
| Docker, Render or Railway, Neon, Vercel | Deployment | Container backend, managed PostgreSQL, static frontend. See [docs/deployment.md](docs/deployment.md). |
| pytest, HTTPX | Tests | Real database and real MCP, with a fake model. |

No RAG or vector database: menus are structured data, and filters need exact matches.

## Local setup (PowerShell)

Requirements: Python 3.12, Node.js, Docker Desktop (Linux containers).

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
& $python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8010
```

### Dataset

The official dataset is not committed. Download the Twiggy Genie v1 ZIP from the challenge materials into the project root, then:

```powershell
$archive = Get-Item .\1797832421911-twiggy_genie_v1.zip
if ((Get-FileHash $archive.FullName).Hash -ne "C05D33D4D9099778D618B759B38C6C995690047E83B50CB12BA56AD35CE5C68F") { throw "Unexpected v1 archive" }
Expand-Archive -LiteralPath $archive.FullName -DestinationPath data
.\.venv\Scripts\python.exe scripts/validate_dataset.py
.\.venv\Scripts\python.exe -m scripts.seed
```

The validator reports documented dataset warnings (see [docs/dataset.md](docs/dataset.md)).

### Genie and web app

Add to `.env`: `GEMINI_API_KEY`, `GENIE_MODEL` and a persistent `GENIE_STATE_KEY` (a Fernet key). Optional Groq fallback: `GENIE_FALLBACK_PROVIDER=groq`, `GROQ_API_KEY`, `GENIE_GROQ_MODEL`. Then:

```powershell
Set-Location frontend
npm ci
npm run dev
```

Open <(https://twiggy-genie-delta-livid.vercel.app/)>, create an account and check city, diet, allergens and budget in Profile before ordering. Orders and delivery tracking are simulated.

For a production build use `npm run build`. Set `VITE_API_URL` to the public API base including `/api`, and set `WEB_ALLOWED_ORIGINS` on the backend to the exact frontend origin.

## Evaluation results

`python -m evals.run` runs all 40 official sample intents against the real stack (real HTTP, real MCP, PostgreSQL, live model) and `python -m evals.report` summarizes them. Method: [evals/README.md](evals/README.md). Details: [docs/genie-usability.md](docs/genie-usability.md).

| Metric | Original baseline | Earlier comparison | Current |
| --- | ---: | ---: | ---: |
| Scorable passes | 30/37 (81.1%) | 29/35 (82.9%) | **34/38 (89.5%)** |
| Scoring failures | 7 | 6 | 4 |
| Dataset-blocked intents | 2 | 2 | 2 |
| Provider failures | 1 | 3 | 0 |
| Constraint violations | 0 | 0 | **0** |
| Mean attempt latency | 9.61 s | 10.68 s | 1.74 s |
| Mean tool calls per attempt | 1.02 | 0.79 | 0.93 |
| Estimated token cost | $0.00528 | $0.00497 | $0.00561 |

Notes:

- The 4 remaining failures are honest "nothing matches" answers: two cities had no open, eligible chicken biryani for the quantity and budget, and two dessert searches had nothing eligible under the limits. The agent does not break a rule to find a match.
- Intents 5 and 6 are dataset-blocked: no paneer biryani exists in Pune, and "Spice House 7" does not exist. The agent invents nothing.
- Latency excludes retry backoff and pacing. Costs are estimates from reported tokens at published prices. Runs used different environments and fallback settings, so numbers are descriptive.
- Example fix: a generic "dessert" request was first searched as a dish name, but the catalogue stores desserts as a cuisine. It now maps to the category with all limits kept. See [docs/engineering-failures.md](docs/engineering-failures.md).

## Performance

`python -m evals.load` tests 10, 25 and 50 concurrent users against a disposable PostgreSQL, with no live model calls. Profiling found that each client rebuilt a TLS context (about 330 ms) that blocked the event loop. Reusing one context cut MCP p95 at 50 users from **21.6 s to 4.3 s** and raised throughput from about 2 to 11 operations per second. This was measured on one laptop and does not prove production capacity. Details: [docs/performance.md](docs/performance.md).

## Tests

```powershell
& $python -m pytest -q
Set-Location frontend; npm run build
```

The backend suite (130+ tests) uses real PostgreSQL and the real MCP SDK with a synthetic model, so it needs no API key. Two live-provider smoke tests are opt-in. `npm run test:ui` runs Playwright through the browser and needs a working Gemini key.

## Configuration

| Variable | Purpose |
| --- | --- |
| `DATABASE_URL` | PostgreSQL URL (`postgresql+psycopg://...`) |
| `GEMINI_API_KEY`, `GENIE_MODEL` | Primary model |
| `GENIE_STATE_KEY` | Fernet key that protects pending approvals. Keep it persistent and secret. |
| `GENIE_FALLBACK_PROVIDER`, `GROQ_API_KEY`, `GENIE_GROQ_MODEL` | Optional Groq fallback |
| `GENIE_CIRCUIT_THRESHOLD`, `GENIE_CIRCUIT_COOLDOWN` | Circuit breaker (3 failures, 30 s) |
| `GENIE_MAX_ACTIVE_TURNS` | Chat turns allowed at once per process |
| `CONFIRMATION_TTL_SECONDS` | Confirmation lifetime (default 300) |
| `ORDER_STEP_SECONDS` | Simulated status step (default 60) |
| `ROAD_DISTANCE_MULTIPLIER`, `DELIVERY_SPEED_KMH` | ETA model (1.2 and 25) |
| `MCP_ALLOWED_HOSTS`, `MCP_ALLOWED_ORIGINS` | Required on a deployed server |
| `WEB_ALLOWED_ORIGINS` | Allowed browser origins |
| `WEATHER_ENABLED` | Set to `false` to use time of day only |
| `TWIGGY_ENV`, `DB_SSLMODE` | Production mode and database TLS |

Never commit `.env` or any file with keys. See [.env.example](.env.example).

## Project layout

```text
backend/app/
  api/         REST routes
  services/    search, cart, orders, ETA, suggestions
  guardrails/  diet and allergen rules
  models/      database tables
  mcp/         MCP server, tools and contracts
  agent/       LangGraph workflow, model providers, chat storage, Hinglish
backend/alembic/   migrations        backend/tests/   automated tests
frontend/src/      React app, voice helpers
evals/             live eval runner, reports, load tests
scripts/           seed and dataset validation
docs/              guides and logs
```

