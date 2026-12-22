# Phase 6B performance and reliability

## Reproduce

Run from the repository root with Python 3.12, installed backend requirements, the official dataset and Docker.

```powershell
.\.venv\Scripts\python -m evals.load --output evals/load-local.json
.\.venv\Scripts\python -m pytest -q -k 'not test_live_gemini'
```

The load runner creates disposable PostgreSQL, migrates and seeds it, starts a single Uvicorn process on an ephemeral loopback port, and exclusively uses real authenticated HTTP and the official MCP SDK for the timed traffic. The deterministic chat workload substitutes only the Gemini extractor with a 750 ms coroutine returning a cart-view intent. It makes zero paid calls. Live Gemini is a separate opt-in command with an explicit user count, for example `python -m evals.load --provider gemini --users 2 --output evals/load-gemini.json`. No live Gemini load was run in Phase 6B.

Each wave launches one operation per simulated user at once. The MCP wave initializes an SDK client and fetches an eligible menu. The chat wave sends one SSE chat turn through LangGraph and MCP. Registration, seeding and post-wave correctness probes are outside the timer. Throughput counts successful operations divided by wall time including failed operations. Percentiles are nearest-rank, success-only end-to-end latencies. Database counts sample pg_stat_activity approximately every 25 ms, excluding the sampling connection and including idle and coordination sessions. Sampling can miss short peaks.

## Observed local results

Single wave per cell on the existing Windows development machine with Docker PostgreSQL 17. Baseline and bounded processes overlapped during some waves, alongside other development services. Use this table to compare observed behavior and connection pressure. It does not isolate causal latency effects or establish a sustainable capacity.

| Workload | Users | Variant | Successful/s | p50 / p95 (s) | Errors | DB peak |
| --- | ---: | --- | ---: | --- | --- | ---: |
| MCP | 10 | baseline | 2.03 | 3.30 / 4.70 | 0/10 | 10 |
| MCP | 25 | baseline | 2.10 | 6.92 / 10.44 | 0/25 | 12 |
| MCP | 50 | baseline | 0.89 | 33.45 / 50.45 | 0/50 | 15 |
| Chat | 10 | baseline | 1.87 | 5.30 / 5.34 | 0/10 | 18 |
| Chat | 25 | baseline | 1.07 | 23.19 / 23.45 | 0/25 | 33 |
| Chat | 50 | baseline | 0 | unavailable | 50/50 | 55 |
| MCP | 10 | bounded | 0.93 | 6.64 / 9.50 | 0/10 | 9 |
| MCP | 25 | bounded | 0.65 | 22.45 / 35.83 | 0/25 | 16 |
| MCP | 50 | bounded | 0.89 | 36.78 / 50.67 | 0/50 | 16 |
| Chat | 10 | bounded | 0.57 | 17.23 / 17.47 | 0/10 | 20 |
| Chat | 25 | bounded | 0.51 | 46.98 / 47.25 | 1/25 | 36 |
| Chat | 50 | bounded | 0.43 | 50.67 / 50.88 | 28/50 | 35 |

At 50 chat users, the baseline recorded 4 HTTP read timeouts, 42 task timeouts and 4 agent errors. The bounded wave returned 26 retryable HTTP 503s and 2 agent errors. It completed 22 turns. The observed connection peak fell from 55 to 35, while successful requests still had high latency. This is controlled degradation under the tested overload. At 25 users the connection peak rose from 33 to 36. MCP-only waves completed but had high tail latency. The benchmark does not establish production readiness or isolate which host resource contributed most to latency.

## Fixes and verification

- Chat retains one physical PostgreSQL connection for its session advisory lock per admitted turn. The measured connection growth under concurrent chat motivated a configurable per-process cap of 24 active turns. Capacity waits up to 250 ms before returning 503 with Retry-After. The per-user lock still coordinates across workers and conversations. Do not derive production worker counts from this single-machine run.
- SQLAlchemy defaults to eight pooled plus eight overflow connections per worker and a three-second pool wait. Connections use a five-second connect timeout, 15-second statement timeout and five-second lock timeout. FastAPI maps pool timeout and operational database failures to retryable 503. The forced exhaustion test held the only available connection, verified 503, released it and verified normal authentication behavior again. No server-side pool exhaustion was proven in the 50-user waves.
- Chat closes its authentication session in a worker thread before admission. Cleanup is in a finally block around the whole turn. Existing provider and MCP timeouts stay in place. Provider failure and uncertain-mutation tests use deterministic failure injection and verify reconciliation without mutation replay.
- A forced Uvicorn process restart after durable turn admission verified that the next process could acquire the user's lock and reconcile the interrupted turn via view_cart and list_orders. Existing checkout rollback and contention tests verify one committed order at most and no partial order after injected failure.
- The original post-wave overlap probe missed its 750 ms window. It was changed to use a dedicated eight-second simulated turn and rerun independently. It checks simultaneous conversations, duplicate request IDs, cross-user cart and order isolation, and two MCP placement calls on the same confirmation.

Raw waves are recorded in evals/load-baseline.json, evals/load-bounded.json and evals/load-probes.json. SQL pool limits and chat limits apply per worker, and the app may also have admin or monitoring connections. No sustained or distributed load, provider quota capacity, live Gemini latency, or production infrastructure was measured.

## Phase 6C — TLS setup on the async request path

Phase 6B's bounded run recorded a 50-user MCP p95 of 50.67 s while other runs and local services were active. The fresh profiled baseline isolated the load phases from each other and reproduced a 21.58 s MCP p95 at 50 users. The improvement below uses that fresh baseline as its comparator. Treat both as burst measurements on this Windows host, with one run per cell.

### Root cause and decision

Each benchmark MCP client and each internal Genie MCP client constructed an HTTPX async client with a new verified TLS context. HTTPX loads its CA bundle synchronously during construction, even when the downstream endpoint uses plain loopback HTTP. In a local 15-construction microbenchmark, a new SSL context averaged 330 ms and constructing a client with a prebuilt context averaged about 0.1 ms. In the fresh baseline, TLS setup alone consumed 35.78 s of aggregate time in the driver and 26.95 s on the server. The 25 ms server heartbeat had a worst tick of 11.42 s.

Genie now warms and reuses a CA-verified SSLContext. The benchmark also reuses a verified context during the test. Both still construct independent clients and sessions with per-user Authorization headers. Pooled connections, authenticated token validation, PostgreSQL user ownership, checkout transactions and lock lifetimes keep their existing semantics. No credentials, profile data or auth decisions are cached. Per-client TLS setup in the profiled rerun was at most 0.03 ms, excluding initial context construction. The longest server heartbeat tick fell to 322 ms.

The SDK initialization p95 after the change was 1.04 s and the menu round-trip p95 was 3.26 s, aggregated across the timed MCP waves. This includes transport, auth, worker scheduling and tool execution. Server SDK dispatch p95 was 898 ms before and 679 ms after, excluding the outer auth middleware.

### Database evidence

Profiled end-to-end SQL execution p95 was 51 → 43 ms for token lookup, 53 → 44 ms for catalogue statements and 73 → 71 ms for the try-advisory-lock statement. Pool acquisition, including any connection creation and pre-ping, was 205 → 89 ms at p95. The server opened 129 → 128 physical database connections over the entire run, including setup and correctness probes. No PostgreSQL Lock wait was sampled in either run. Short waits between samples remain possible.

Representative isolated EXPLAIN ANALYZE plans used access_tokens_pkey for a digest lookup (0.021 ms execution) and restaurants_pkey plus ix_dishes_restaurant_id for the one-restaurant menu (0.096 ms execution). Engine timing includes client round trips and scheduler effects, so it is higher than PostgreSQL execution time. Menu still reads restaurant and profile and runs a joined candidate query. Token verification remains per MCP request. The measurements did not justify an index migration, removing required checks, broad query rewrites or pooling the advisory-lock connections.

### Same workload before and after

Each row reports **before → after**. Percentiles are successful operations only. The chat cap was 24 in both variants. Gemini was replaced with the same 750 ms deterministic extractor in both runs.

| Workload | Users | Successful | Successful/s | p50 (s) | p95 (s) | Errors | DB peak |
| --- | ---: | --- | --- | --- | --- | --- | --- |
| MCP | 10 | 10 → 10 | 1.89 → 9.28 | 2.50 → 0.77 | 5.11 → 1.06 | 0 → 0 | 12 → 13 |
| MCP | 25 | 25 → 25 | 2.07 → 11.11 | 6.08 → 2.05 | 10.73 → 2.23 | 0 → 0 | 12 → 13 |
| MCP | 50 | 50 → 50 | 1.99 → 11.43 | 14.69 → 3.70 | 21.58 → 4.34 | 0 → 0 | 12 → 16 |
| Chat | 10 | 10 → 10 | 1.71 → 4.38 | 5.75 → 2.17 | 5.84 → 2.28 | 0 → 0 | 18 → 18 |
| Chat | 25 | 24 → 24 | 1.69 → 7.31 | 14.00 → 3.09 | 14.20 → 3.27 | 1 → 1 | 32 → 32 |
| Chat | 50 | 24 → 24 | 1.49 → 5.39 | 15.86 → 4.25 | 16.05 → 4.45 | 26 → 26 | 40 → 35 |

All non-successes in the table were deliberate HTTP 503 admission rejections. Both runs passed the overlap, isolation and duplicate checkout probes. The 50-user MCP result met the sub-five-second p95 target on this setup. These are single-machine bursts, not an estimate of sustained or deployed capacity.

### The two historical chat errors

Phase 6B classified both as generic agent errors and kept neither their failure stages nor their underlying exceptions. The high event-loop stall observed during Phase 6C is consistent with a missed timeout, but the exact historical causes cannot be established. Neither fresh wave reproduced those errors. Failed turns now retain a sanitized stage and exception type in metrics. The load runner can collect those diagnostics after a wave. Exception messages and credentials are excluded, and public error codes and mutation recovery behavior are unchanged.

### Repeat the profiled workload

```powershell
.\.venv\Scripts\python -m evals.load --profile --output evals/load-profile-local.json
.\.venv\Scripts\python -m pytest -q -k 'not test_live_gemini'
```

Saved artifacts under evals/ include load-profile-before.json, load-profile-after.json, the corresponding .server.json files and load-query-plans.json. Run the workload without a competing benchmark for comparable results. Tool counts and server timings include setup and probes where indicated. The measurements do not cover remote TLS network latency, load balancers, sustained traffic or provider capacity. No paid Gemini call was made.
