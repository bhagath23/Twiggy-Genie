# Genie conversation API

All routes require the existing Authorization bearer header. A user can own multiple conversations. They share the user's commerce cart.

| Method and path | Contract |
| --- | --- |
| POST /api/conversations | Create a conversation. Returns 201 with its id. |
| GET /api/conversations | Return this user's conversation IDs and current phases. |
| GET /api/conversations/{id}/messages | Return persisted turns with request ID, user text, response, events, status and metrics. |
| POST /api/conversations/{id}/messages | Send JSON with a fresh UUID request_id and text (up to 2,000 characters). Returns text/event-stream. An explicit confirmation action may send preview_id instead of text. |

SSE event names are tool_started, tool_completed, cart_updated, message_delta, confirmation_required, additional_approval_required, order_placed, error and done. Each data field is JSON. Tool events expose the tool name, elapsed time and result code. Cart and confirmation events contain actual MCP results. Confirmation events contain a public preview_id that binds a frontend action to the current stage. The agent emits its formatted answer in a single message delta. It does not stream private reasoning. A client that disconnects can retrieve the turn through the messages endpoint.

## Runtime configuration

| Variable | Default or setup |
| --- | --- |
| GENIE_PROVIDER | gemini, the implemented provider |
| GENIE_MODEL | gemini-3.1-flash-lite, configurable to a Gemini model with function calling |
| GEMINI_API_KEY | Set privately in the server environment or ignored .env. GOOGLE_API_KEY is also accepted. |
| GENIE_STATE_KEY | Required shared Fernet key. Generate once and persist across restarts and workers. |
| GENIE_MCP_URL | http://127.0.0.1:8010/mcp. Remote endpoints require HTTPS. Only configure a trusted server. |
| GENIE_MODEL_TIMEOUT / GENIE_MCP_TIMEOUT | 8 / 10 seconds |
| GENIE_TURN_TIMEOUT / GENIE_TOOL_LIMIT | 45 seconds / 10 commerce calls |

The Gemini adapter uses the generateContent API with a forced record_intent function declaration. Its arguments describe an action, a target and structured food preferences. The provider receives user text and food filters only. The application sends the user's bearer directly to the configured MCP endpoint. Credentials are never included in model instructions or tool schemas.

## LangGraph and confirmation

A request-scoped graph routes classify to handle, checkout, reconcile or the end of the turn. The graph state carries the selected route and final message. Its per-turn context carries validated filters, recent dish and order IDs, the authenticated MCP client, and the pending checkout stage. There are no model-selected commerce tool loops.

Literal find, add and named removal commands preserve dish variants before any provider call. Free-form requests are still parsed by the configured provider and validated in code. A numbered chat prefix is accepted for commands while checkout approval still uses the original utterance. Named partial removals update the matched cart line. Mixed mutations ask which edit to make first.

Relative discovery compares the most recent recommendation's catalogue price or spice level. Same-restaurant discovery uses the cart's restaurant or the last recommendation when the cart is empty. When a cart has items, “order it” previews that cart. It never substitutes a later recommendation or creates an order without approval.

Handle applies validated filters to real search or menu calls. Price, ETA, diet and excluded allergens accumulate conservatively. Catalogue search and checkout also enforce the stored user profile. A fresh conversation starts with new conversation filters. The shared cart retains its staged restrictions. Quantity adjustments and replacements use atomic replacement when additional constraints must travel with the edit.

Genie asks one question for an unspecified meal or a missing edit target. It selects an eligible result when enough information exists, preferring exact names and then simulated ETA. It reports an unavailable match without inventing a substitute. For multiple orders without a known target it asks for the order ID. Natural-language extraction still depends on the configured Gemini model. Structured validation cannot establish that every phrase was interpreted as intended.

Checkout phases are normal, awaiting_confirmation and awaiting_additional_acknowledgement. An ordering turn stages items and previews the cart, then ends. A later turn needs a matching public action ID or an exact approval such as “yes”, “confirm” or “i approve”. The model has no place-order function. The deterministic checkout node submits the private confirmation. If Commerce returns a challenge it stores that challenge and waits for another turn. Rejection leaves cart contents intact. A stale or expired confirmation triggers a new preview which still needs approval. “Preview my cart” explicitly starts a fresh preview. As in the underlying protocol, an authenticated external client can send approval programmatically.

## Storage, concurrency and recovery

Alembic creates conversations and conversation_turns. Conversation state stores the owner, structured memory and encrypted pending capability. Commerce determines expiry. Expired ciphertext may remain until the next turn. Turn rows retain user-visible messages, sanitized tool outcomes, elapsed times and Gemini token counts when supplied. Protect the state key separately from PostgreSQL backups. Replacing it while previews are outstanding makes those previews unreadable.

Admission takes a PostgreSQL session advisory lock derived from the authenticated user ID. It checks ownership and the unique owner/request_id pair, saves a running turn and consumes any persisted pending state in a short transaction. A dedicated unpooled connection retains the lock while the transaction is closed. Each active turn therefore uses one PostgreSQL connection in addition to short-lived commerce sessions. Size worker concurrency and database capacity together. A second overlapping turn receives HTTP 409 even in a different conversation. A duplicate request also receives 409. Read message history to recover the original result.

Only redacted public events are stored. The final confirmation event is emitted after pending state is committed. If a worker dies after a mutation but before saving its response, the running turn remains in PostgreSQL and the lock is released when its connection closes. The next turn reconciles via view_cart and list_orders, reports the current state and ends. An ambiguous network outcome never triggers an automatic retry of an add, replacement or placement. This is reconciliation, not distributed exactly-once delivery. Direct REST or MCP edits outside Genie still rely on Commerce's cart version and preview checks.

## Verification boundary

Deterministic integration tests substitute only the model extractor in the agent workflow. They use the official MCP client, a real HTTP MCP server and a disposable PostgreSQL database. The separate live Gemini test runs when a supported API key is available. No model quality score is inferred from mocked classifications.

## Phase 6D provider reliability

Gemini remains primary. Set GENIE_FALLBACK_PROVIDER=groq, GROQ_API_KEY and optionally GENIE_GROQ_MODEL to enable Groq. The default fallback model is openai/gpt-oss-20b. Leave GENIE_FALLBACK_PROVIDER blank to send intent data only to Gemini. Enabling fallback allows the configured Groq service to receive the same message and structured food context on eligible failures.

The intent adapter validates the provider function name, action, target and allowlisted catalogue filters before LangGraph routes the result. Both providers receive only the record_intent declaration. Neither receives bearer or checkout capabilities. The retries and fallback end before commerce tool execution. The existing deterministic confirmation path bypasses the model, and uncertain mutations still use cart/order reconciliation.

GENIE_MODEL_TIMEOUT defaults to 8 seconds per attempt. GENIE_PROVIDER_BUDGET defaults to 24 seconds across all attempts and backoff. GENIE_PROVIDER_RETRIES defaults to 1 and is capped at 2. Network errors, timeouts, 429 and 5xx can retry with bounded exponential backoff. Retry-After delays above two seconds skip immediate retry and open the circuit. Malformed output, unavailable models and open or unconfigured providers may fall back directly. Credential and ordinary request rejections stop the turn, so configuration errors remain visible.

The circuit is local to the worker and provider/model. GENIE_CIRCUIT_THRESHOLD defaults to 3 tracked failures and GENIE_CIRCUIT_COOLDOWN defaults to 30 seconds. After cooldown, one probe is admitted. The breaker state resets when the worker restarts. Persisted model metrics include the provider, model, outcome category, HTTP status where available, attempt duration, retry hint and reported usage. Requests, raw errors and credentials are omitted. The client still receives the existing AGENT_UNAVAILABLE error when no intent can be obtained.

Previous live checks observed model HTTP 404 and read timeouts. Older generic failure records cannot identify each historical cause. During this phase Gemini passed live; Groq was tested with mocked HTTP responses because GROQ_API_KEY was absent. To verify a configured Groq credential, run:

```powershell
.\.venv\Scripts\python -m pytest backend/tests/test_providers.py::test_live_groq -q -rs
```

The representative live rerun sent intents 1, 2, 4, 6, 8 and 13 through real Gemini, MCP and disposable PostgreSQL. All six Gemini extractions succeeded on their first attempt. Five scorable intents passed, and intent 6 retained its dataset-blocked verdict. Mean end-to-end latency was 1.17 seconds. Observed usage was 2,099 input and 193 output tokens, estimated at $0.00081425 at standard Gemini 3.1 Flash-Lite rates. Actual billing is unavailable. See evals/provider-reliability.jsonl and its summary. [Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing#gemini-3.1-flash-lite) · [Groq model and tool support](https://console.groq.com/docs/model/openai/gpt-oss-20b)
