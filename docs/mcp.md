# Twiggy Genie MCP

Start PostgreSQL and the FastAPI server using the root README. Connect a Streamable HTTP client directly to `http://127.0.0.1:8010/mcp`. The transport is stateless. Every request needs an Authorization bearer header. Obtain a fresh evaluation account in PowerShell:

```powershell
$base = 'http://127.0.0.1:8010'
$profile = '{"city":"Bengaluru","diet":"veg","allergens":["peanut"],"budget":500}'
$token = (Invoke-RestMethod "$base/api/eval/token" -Method Post -ContentType application/json -Body $profile).token
```

### Official Inspector

This CLI example installs the Inspector and its compatible Node runtime under the temporary directory. Run it in the same PowerShell window. Supplying the header directly to the CLI keeps the bearer out of npm command logs. Treat process arguments and Inspector output as private.

```powershell
$inspectorDir = Join-Path $env:TEMP 'twiggy-inspector'
npm install --prefix $inspectorDir node@24.22.1 @modelcontextprotocol/inspector@2.20.0
$nodeDir = Join-Path $inspectorDir 'node_modules/node/bin'
$node = Join-Path $nodeDir 'node.exe'
$inspector = Join-Path $inspectorDir 'node_modules/@modelcontextprotocol/inspector/clients/launcher/build/index.js'
$env:Path = "$nodeDir;$env:Path"
& $node $inspector --cli "$base/mcp" --transport http --method tools/list --header "Authorization: Bearer $token"
& $node $inspector --cli "$base/mcp" --transport http --method tools/call --tool-name view_cart --header "Authorization: Bearer $token"
```

### Tool contracts

Use tools/list for the complete JSON input and output schemas. Arguments are top-level JSON fields. Unknown fields are rejected. Catalogue filters, quantities, diets, allergens and integer INR limits follow the [catalogue](catalogue.md) and [checkout](checkout.md) contracts.

| Tool | Example arguments | Structured success output |
| --- | --- | --- |
| search_restaurants | `{"dish_name":"dosa","limit":3}` | Matching restaurants with eligible dishes and total restaurant count. Optional `restaurant_id` scopes the search to an exact catalogue ID. For an empty named search, optional `explain_no_match` can return aggregate diet, allergen or closed-restaurant blockers without returning ineligible dishes. |
| get_menu | `{"restaurant_id":"R001","max_spice":2}` | Restaurant summary, eligible dishes, simulated ETA and budget flags |
| add_to_cart | `{"dish_id":"D0001","quantity":1,"excluded_allergens":["peanut"]}` | Updated cart. Optional diet, excluded_allergens and max_budget persist |
| view_cart | `{}` | Version, restaurant, items, total, limits and ETA |
| set_cart_quantity | `{"dish_id":"D0001","quantity":2}` | Updated cart, with 1–99 units per line |
| remove_from_cart | `{"dish_id":"D0001"}` | Updated cart |
| replace_cart_item | `{"old_dish_id":"D0001","dish_id":"D0005","quantity":1}` | Updated cart after atomic replacement, accepts add constraints |
| clear_cart | `{}` | Empty cart |
| preview_order | `{}` | Cart summary, delivery city, additional_required, confirmation_id and expires_at |
| place_order | `{"confirmation_id":"<from preview>"}` | order_id, total and status, or a staged acknowledgement response |
| list_orders | `{}` | orders array with ID, total, status and creation time |
| track_order | `{"order_id":"<returned UUID>"}` | Order, purchased item snapshots and timestamped status history |
| cancel_order | `{"order_id":"<returned UUID>"}` | Cancelled order and history when cancellation is allowed |

After the user approves a preview, send its confirmation ID. If the result contains ADDITIONAL_CONFIRMATION_REQUIRED and an acknowledgement challenge, obtain separate approval, then send both confirmation_id and acknowledgement to place_order. A stale or expired confirmation requires another preview. The protocol enforces sequencing. It cannot independently verify the client's consent conversation.

Successful responses contain structuredContent and a JSON text representation. Rejected operations return isError with a structured code, including DIET_VIOLATION, ALLERGEN_VIOLATION and the checkout confirmation errors. A challenge with an acknowledgement value is a successful intermediate result.

### Deployment boundary

REST and MCP share the database token digest and expiry lookup. Each authenticated HTTP request carries its own server-resolved UUID. Each tool execution runs synchronous database work in a worker thread with its own session. The registry holds tool definitions only. Restaurant descriptions, password hashes, token digests and database objects are excluded from public output.

For deployment, terminate TLS at a trusted proxy and configure comma-separated MCP_ALLOWED_HOSTS (exact external host and port as received) and MCP_ALLOWED_ORIGINS (exact trusted browser origins). Defaults permit localhost and 127.0.0.1 on port 8010. Clients may omit Origin. Keep authorization headers, request bodies and response bodies out of proxy and client logs. Expiry is checked on request admission. There is no OAuth authorization-code flow.
