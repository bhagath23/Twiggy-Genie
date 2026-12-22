# Phase 7A deployment runbook

No cloud resources have been created. The Dockerfile, Render Blueprint, Railway settings and Vercel config are ready for local verification. Apply the cloud steps only after confirming the catalogue use terms and budget.

## Choose hosting

- **Vercel frontend** can use Hobby when the project meets its personal, non-commercial terms. Build a static Vite deployment. [Vercel plans](https://vercel.com/pricing) · [Vite setup](https://vercel.com/docs/frameworks/frontend/vite)
- **Render backend and managed PostgreSQL** start at $7/month for Starter web compute plus $6/month for Basic database compute and storage charges. This repository's Blueprint uses Starter because pre-deploy commands require a paid service. Free web services cold-start and free PostgreSQL expires after 30 days. Use free resources only for an expendable demonstration. [Render Docker pricing](https://render.com/hosting/docker) · [PostgreSQL pricing](https://render.com/hosting/postgresql) · [Free plan limits](https://render.com/docs/free)
- **Railway backend and PostgreSQL** can start on Hobby with a $5 monthly minimum that includes $5 of usage. App and database compute, volume and egress can exceed that minimum. The PostgreSQL template is a volume-backed, SSL-enabled single node. Configure backups, and choose a managed HA database if failover is needed. [Railway pricing](https://railway.com/pricing) · [Railway PostgreSQL](https://docs.railway.com/databases/postgresql)

Review vendor prices, plan limits and provider quota before launch. The Phase 6 laptop tests establish neither cloud capacity nor availability.

## Configure the backend

Store these values in the backend service's secret manager. Keep all except the public API base out of the Vercel project.

| Variable | Value |
| --- | --- |
| TWIGGY_ENV | production |
| DATABASE_URL | Provider-issued direct PostgreSQL URL on the private network. Both postgres:// and postgresql:// are normalized to psycopg. |
| DB_SSLMODE | require at minimum. Use verify-full with the provider CA and matching hostname where available. |
| GEMINI_API_KEY / GROQ_API_KEY | The corresponding server-side provider credentials |
| GENIE_PROVIDER / GENIE_MODEL | gemini / gemini-3.1-flash-lite |
| GENIE_FALLBACK_PROVIDER / GENIE_GROQ_MODEL | groq / openai/gpt-oss-20b |
| GENIE_STATE_KEY | One persistent Fernet key shared by all backend instances |
| WEB_ALLOWED_ORIGINS | Exact Vercel HTTPS origin, with no trailing slash. Use comma-separated exact origins for authorized preview frontends. |
| MCP_ALLOWED_HOSTS | Optional exact additional public hostnames. The service's generated Render or Railway hostname is recognized automatically. |
| MCP_ALLOWED_ORIGINS | Optional exact HTTPS browser origins. By default inherits the web allowlist. MCP SDK clients can omit Origin. |
| GENIE_MCP_URL | Leave unset to use the same service's loopback /mcp. An explicit remote URL must use HTTPS. |
| WEB_CONCURRENCY / GENIE_MAX_ACTIVE_TURNS | 1 / 8 |
| DB_POOL_SIZE / DB_MAX_OVERFLOW / DB_POOL_TIMEOUT | 5 / 3 / 3 seconds |

Generate a state key once, without displaying it. On PowerShell with trusted clipboard access, use the following and paste the value directly into the secret manager. Clear it from the clipboard after saving. Keep a protected backup of the key separate from database backups. Restarts and deploys reuse it.

```powershell
.\.venv\Scripts\python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())" | Set-Clipboard
# Paste into the secret manager, then clear the clipboard.
Set-Clipboard -Value ''
```

Restoring pending encrypted approvals requires the same key. A planned rotation first quiesces writers, clears pending conversation capabilities and expires unused order confirmations, then rolls out the new key. Keep all users, carts, orders and history. Routine deploys perform no rotation.

## Render

1. Use a private repository and create PostgreSQL in Singapore, or choose one shared service/database region and change the Blueprint region. Use a persistent plan for a persistent environment. Copy the database's **internal** URL into the secret field.
2. In **Blueprints → New Blueprint**, select the repo and root render.yaml. Review Starter charges before applying. Fill its secret prompts and the production web origin. Keep automatic deploy disabled until bootstrap and security checks pass. The Blueprint attaches to the database through its existing URL and creates no separate database.
3. Confirm the pre-deploy command is `python -m scripts.migrate` and the health path is `/ready`. The Docker CMD starts Uvicorn on the injected PORT. [Blueprint reference](https://render.com/docs/blueprint-spec) · [Pre-deploy behavior](https://render.com/docs/deploys)
4. Seed once from an authorized operator workstation as described below. Deploy the frontend to Vercel and verify the public HTTPS endpoints.

## Railway

New Railway services use current dashboard settings or Railway Infrastructure as Code. This runbook uses the dashboard, avoiding the legacy railway.toml path. [Railway configuration guidance](https://docs.railway.com/config-as-code)

1. In one project and environment, add the PostgreSQL service and keep its persistent volume. Name it Postgres or update the reference in deploy/railway.env.example. Enable backups and verify the region.
2. Add a service from the private Git repo. Use root `/` and root Dockerfile. Leave Start Command empty for the image CMD. Set one replica and disable automatic deployment until the settings are saved.
3. In Variables, use deploy/railway.env.example as the reference and provide the secrets. Set DATABASE_URL to the private variable reference `${{Postgres.DATABASE_URL}}`.
4. In Deploy settings, set **Pre-deploy Command** to `python -m scripts.migrate`, **Healthcheck Path** to `/ready` and the timeout to 120 seconds. In Networking, generate the public HTTPS domain. Railway supplies PORT and the generated hostname. For a custom hostname, add it to MCP_ALLOWED_HOSTS.
5. Deploy only when authorized. Seed once, then verify the public endpoints. [Pre-deploy commands](https://docs.railway.com/deployments/pre-deploy-command)

## Seed privately and retain state on upgrades

The image ships migrations and excludes local environment files, raw catalogue data, tests and eval artifacts. Place the original dataset only on an authorized operator machine. Obtain the release using the official challenge materials and verify it as described in README. Connect the operator through a trusted private route or the provider's restricted external endpoint with TLS. Prefer certificate and hostname verification. Load DATABASE_URL and DB_SSLMODE into a dedicated shell from a protected source and run:

```powershell
.\.venv\Scripts\python scripts/validate_dataset.py
.\.venv\Scripts\python -m scripts.migrate
.\.venv\Scripts\python -m scripts.seed
Remove-Item Env:DATABASE_URL,Env:DB_SSLMODE -ErrorAction SilentlyContinue
```

The seed transaction upserts 120 restaurants and 3,000 dishes by original IDs and leaves user records alone. Raw descriptions never enter PostgreSQL. Keep seeding separate from ordinary deploys. Confirm DATABASE_URL identifies the intended database before running either command. Restrict any temporary public database access after bootstrap.

Future deployments keep the same database and state key. Take and test a backup before schema changes. The migration job uses a PostgreSQL advisory lock and Alembic upgrade head. A competing migration exits for retry. The app never initializes, resets or seeds its database at startup. Favor additive migrations compatible with the previous image and plan a maintenance window for incompatible DDL. An older image may report unready after the schema advances. Treat destructive migration rollback as a separate backup-and-restore decision.

## Vercel and verification

Import the private repo into Vercel. Set **Root Directory** to frontend and use Node 24. frontend/vercel.json selects Vite, npm ci, npm run build and dist. Set VITE_API_URL to the backend's public HTTPS URL ending in /api, then deploy the frontend. The Vercel build rejects missing or local API URLs. The browser connects directly to the backend for SSE. Keep streaming traffic out of Vercel Functions and avoid any additional proxy buffering or compression that delays event delivery.

After authorized deployment:

1. Check HTTPS GET /health for liveness and HTTPS GET /ready for PostgreSQL and the current Alembic revision. On Render, compare the `X-Commit-SHA` response header from /health with the Git revision you intended to deploy. Readiness checks schema, so verify the catalogue separately after bootstrap.
2. Run an allowed-origin CORS check, log in through Vercel and verify incremental SSE tool events. Keep proxy request body and authorization logging disabled. Inspect disconnects and timeouts under the hosting plan.
3. Verify authenticated MCP at the exact HTTPS /mcp path using the official Inspector and a disposable evaluation token. No redirect should be necessary. Check an ordinary preview, approval and duplicate confirmation rejection.
4. Verify the same conversation and cart after a redeploy. Verify both provider keys against their configured models. Review provider rate limits and spend caps before sharing the endpoint.

At one worker the proposed envelope is eight ordinary pool connections plus eight turn-coordination connections, with extra headroom for pre-deploy, overlapping releases and operators. Estimate per worker and replica. Start with one worker on small plans, observe memory and connection use, and budget for the double footprint during rollout. Use direct or session-compatible PostgreSQL connections for advisory locks. Transaction-mode database pooling breaks that coordination. Configure ingress limits for account creation, login, evaluation tokens and chat before exposing the service broadly. Keep the required public evaluation endpoint available for evaluators.

## Secrets and dataset audit

A targeted audit of 158 named blobs reachable from local Git refs found no known Google, Groq or GitHub token signatures, private key blocks, password-bearing PostgreSQL URLs or exact matches to current local secrets. Filename history showed only environment templates. This is a bounded audit of reachable local history and known patterns. Review remote branches and provider credentials separately before making the repository public.

The supplied archive README describes challenge use. No redistribution license was found in the supplied files. Keep the original ZIP and extracted dataset outside public Git, Docker images and public downloads. Existing tracked evaluation evidence and documentation include catalogue-derived names and responses. Review permission for that material and for serving derived data publicly before publishing. Use private deployment or an authorized substitute catalogue if permission is unresolved. No competition data was uploaded during verification.

## Local production verification

```powershell
docker build -t twiggy-genie:phase7a .
.\.venv\Scripts\python -m evals.deployment_smoke
.\.venv\Scripts\python -m pytest -q -k 'not test_live_gemini and not test_live_groq'
```

Local verification uses disposable TLS PostgreSQL and a non-root container. It verifies unready and ready states, CORS, authenticated SDK MCP, an SSE turn without a provider call, two migrations, two seeds and persistence across replacement of the API container. Cloud proxy behavior remains to be verified after deployment.

### Render Free and Neon readiness

Render Free has no pre-deploy migration command. Run the existing locked migration command separately against the intended database before rolling out a new schema. Keep Render's health probe on /ready. A successful process start or /health response only shows that HTTP is running.

Use Neon's direct PostgreSQL URL for the backend and migrations. Neon pooled URLs are normalized to the corresponding direct hostname by the application. Neon's transaction pooler rejects the startup options Twiggy uses for PostgreSQL statement and lock timeouts. Session advisory locks also require a direct connection. TLS parameters, database name, credentials and explicit port stay intact during normalization.

The Render probe can send the public service hostname or a verified custom hostname. The MCP host allowlist applies to /mcp. The /ready route still checks database connectivity and exact migration heads with either probe Host value. [Render health checks](https://render.com/docs/health-checks) · [Neon direct and pooled connections](https://neon.com/docs/connect/connection-pooling)
