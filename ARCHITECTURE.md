# Twiggy Genie architecture

## Phase 1

Uvicorn serves `backend.app.main:app`. GET / returns the application name. GET /health returns a constant liveness response. Neither route reads the dataset or connects to external services. The offline validator in scripts/ uses strict Pydantic records independent of future API schemas.

## Planned system

```text
React + TypeScript + Tailwind CSS
    -> web ordering agent (LangGraph)
    -> authenticated remote MCP server (official Python SDK, Streamable HTTP)
    -> Commerce API (FastAPI)
    -> commerce services and deterministic guardrails
    -> PostgreSQL (SQLAlchemy, Alembic)
```

Phase 2A runs PostgreSQL 17 in Docker Compose. FastAPI uses request-scoped SQLAlchemy sessions. Alembic owns schema changes. The offline seed transaction validates v1 and upserts catalog rows by original ID. See [account and storage contracts](docs/accounts.md) for the implemented endpoints, schema and identity boundary.

- `api/` and `schemas/` handle HTTP and typed request/response contracts. `core/` holds shared configuration.
- `auth/` verifies credentials. Each request must carry authenticated identity through MCP and Commerce. Scope carts, orders, confirmations, retries and conversation state to that identity. Check ownership on every read and write, including by opaque ID.
- `services/` owns transactions and order state. `guardrails/` enforces profile restrictions, allergen checks, budget, availability, totals and confirmation in backend code. Recheck at placement and reject closed restaurants. Calculate ETA from preparation plus travel time.
- `db/`, `models/` and `backend/alembic/` own sessions, SQLAlchemy models and migrations. Preserve dataset IDs.
- `mcp/` adapts Commerce operations to tools. Return explicitly allowed fields only. Exclude restaurant descriptions before any data enters model context, traces or tool output, including apparently benign descriptions.
- `agent/` orchestrates clarification, tool calls and user confirmation. Model output cannot authorize an order. Future evaluations in `evals/` should run at least 25 supplied intents end to end.

## Required future contract

These names and paths are reserved. The dataset does not specify full payload schemas, token lifetime or error formats. Confirm those against the challenge contract before implementation.

| Surface | Planned responsibility |
| --- | --- |
| `POST /api/eval/token` | Implemented. Publicly creates an independent evaluation identity and returns its bearer token. |
| `/mcp` | Serve authenticated MCP over Streamable HTTP. Validate access on each request. |
| `search_restaurants` | Search the catalog by location and filters, returning safe summaries and original IDs. |
| `get_menu` | Look up a restaurant by original ID and return structured dishes with price and dietary information. |
| `add_to_cart` | Validate dish ID, quantity and restrictions before modifying the caller's cart. |
| `view_cart` | Return only the caller's cart and server-calculated totals. |
| `preview_order` | Revalidate the cart and show costs, ETA and confirmation requirements without ordering. |
| `place_order` | Require explicit confirmation bound to the current user and preview. Revalidate and prevent duplicate orders on retry. |
| `track_order` | Return status for an order owned by the caller. |
| `cancel_order` | Check ownership and permitted state transitions before cancellation. |

The samples include a second confirmation above ₹2,000. Verify the exact rule and how confirmation is captured before implementing checkout.


## Phase 2B

Authenticated catalogue routes delegate to services/catalogue.py. One joined catalogue query applies city, availability, text, price, spice and rating constraints. Deterministic Python guardrails check every candidate dish against both diets and the union of allergens. Travel time is calculated once per candidate restaurant. Grouping, ranking and pagination run in memory over the city-scoped candidates. This fits the 3,000-dish v1 dataset. Future MCP adapters can consume the same service and typed outputs. See [catalogue contracts](docs/catalogue.md).

## Phase 2C

Authenticated REST adapters invoke request-scoped cart and order services. The profile row lock serializes cart creation, mutations and checkout with profile updates. Share locks protect prices and restaurant availability through commit. The cart version and a digest of the validated cart and profile bind each preview to its owner. The six checkout tables store carts, cart lines, confirmations, orders, immutable purchase lines and status events. Order reads advance the persisted simulation under an order lock. See the [checkout contract](docs/checkout.md) for stages, timing and cancellation policy.

## Phase 3

The exact /mcp route delegates to the official Python MCP SDK 1.30.0 StreamableHTTPSessionManager. FastAPI lifespan starts and stops the stateless transport. A request-scoped principal comes from the same database-backed bearer check as REST. The MCP adapter runs commerce services directly using independent SQLAlchemy sessions in worker threads. Cart and checkout transactions retain their existing locks. No database migration is required.

At http://127.0.0.1:8010/mcp, clients authenticate with the token issued by POST /api/eval/token. See the [MCP contracts and Inspector walkthrough](docs/mcp.md) for inputs, outputs, approval stages, host and origin configuration and authentication limits.

## Phase 4

The authenticated SSE API persists conversations and turns in PostgreSQL. A per-user advisory lock spans each turn and all conversations for that owner. Persistence transactions close before network I/O. LangGraph routes a classified request to a bounded commerce handler, a deterministic checkout node or a reconciliation node. The Gemini function schema exposes only structured intent extraction. The commerce handler uses official SDK discovery and authenticated Streamable HTTP calls. Short-lived checkout capabilities are encrypted in server-only state. The current cart, prices, order eligibility and lifecycle are always obtained via MCP. See the [agent design and limitations](docs/agent.md).

## Phase 5 — browser client

React, TypeScript, Tailwind CSS and Vite provide the browser client. It uses REST for authentication, profiles, cart summaries and order history. Chat posts a new request UUID and consumes the authenticated SSE response incrementally. Tool activity is collapsible. The client renders backend data as text and reads persisted turns and cart state after the stream completes. Stopping a stream cancels the browser reader; the server may finish the accepted turn. The client polls running history and never retries a mutation automatically.

The bearer is scoped to browser sessionStorage and removed on logout or expiry. Authenticated previews and separate budget approvals submit the public preview binding to the agent. Private confirmation capabilities remain on the server. Order status is refreshed from the simulator on the Orders screen. The FastAPI CORS allowlist uses exact configured origins; the MCP transport retains its own host and origin checks. VITE_API_URL is public build-time configuration.

## Phase 6A

The evaluation runner boots disposable PostgreSQL and an isolated Uvicorn process, seeds the catalog and calls the authenticated evaluation and conversation endpoints. Genie then uses the official MCP SDK against that same process over real HTTP. The runner checks committed cart and order rows and appends one evidence record per intent. Provider calls stay live. Evaluation state and test credentials remain isolated from development.

## Phase 6B

A per-worker admission limit caps concurrent Genie coordination connections while PostgreSQL advisory locks continue to serialize each user across workers. SQLAlchemy pool checkout and database statement and lock waits are bounded. Overloaded HTTP requests can return retryable 503. See [performance and reliability](docs/performance.md).

## Phase 6D

A provider-neutral intent adapter keeps Gemini primary and supports opt-in Groq fallback. Attempt timeouts, backoff, a total budget and per-worker circuit breakers surround only structured extraction. LangGraph still validates constraints and owns the checkout transition. See [provider policy and verification](docs/agent.md#phase-6d-provider-reliability).

## Phase 7A

The static Vercel frontend calls the HTTPS backend directly for SSE. Render or Railway terminates TLS and forwards to the non-root Docker service. Public SDK clients connect to /mcp over HTTPS, and Genie uses the same MCP route over loopback by default. Managed PostgreSQL holds all persistent data. A serialized pre-deploy migration advances the schema, while private seeding is an explicit operator action. /health reports liveness and /ready checks the migrated database. See the [deployment runbook](docs/deployment.md).
