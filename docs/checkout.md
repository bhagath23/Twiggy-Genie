# Simulated checkout

All paths below are under /api and require the authenticated caller's bearer token. Use one request-scoped database session per service call. On exceptions, roll back or close the session. A successful mutation commits before returning.

| Method and path | Contract |
| --- | --- |
| GET /cart | Current version, items, unit prices, total INR, limits, restaurant and ETA. Includes items that have since become ineligible so they can be removed. |
| POST /cart/items | Add a quantity to a dish. Body requires dish_id and quantity. |
| PATCH /cart/items/{dish_id} | Set an existing line's quantity with a quantity field. |
| PUT /cart/items/{dish_id} | Atomically replace this line using an add-item body. If the destination already exists, quantities combine. |
| DELETE /cart/items/{dish_id} | Remove one line even if the profile or availability changed. |
| DELETE /cart | Clear items and staged restrictions. |
| POST /orders/preview | Validate the whole cart and return its summary, additional_required, confirmation_id and expires_at. |
| POST /orders | Supply confirmation_id and, for staged acknowledgement, acknowledgement. Success returns order_id, status and total. |
| GET /orders | Current user's order summaries, newest first. |
| GET /orders/{order_id} | Current status, immutable purchased items and timestamped history. |
| POST /orders/{order_id}/cancel | Cancel a PLACED or ACCEPTED order and return its history. |

Quantities are integers from 1 to 99 per dish including previous additions. Add and replace accept optional diet, excluded_allergens and max_budget. Diets accumulate, exclusions combine, and a new explicit cap can only tighten an existing one. Clear the cart or remove the final item to start fresh. Changing restaurants requires an empty cart. Cart mutations increment the version once. Repeating an identical quantity update leaves it unchanged.

Checkout reads prices and eligibility from locked catalogue records. ETA uses the longest preparation time in the cart plus simulated travel once. A profile without an actual delivery address can use its city reference point for simulation. The summary identifies the delivery city, nullable delivery_address and whether coordinates are estimated.

## Confirmation exchange

1. Preview receives a random single-use confirmation. The database retains its digest, owner, expiration, cart version and fingerprint of the priced cart and profile.
2. Send the confirmation ID to POST /orders after the user approves the preview. A valid ordinary request places the simulated order.
3. When total exceeds ₹2,000 **or the staged maximum exceeds the current profile default**, the first valid attempt returns HTTP 200 with code ADDITIONAL_CONFIRMATION_REQUIRED, a random acknowledgement challenge and its expiry. An exact ₹2,000 total only needs this step when the budget condition applies.
4. After separate user acknowledgement, submit both values. The challenge expires after 60 seconds or at preview expiry, whichever is earlier. Repeating the first stage rotates the challenge. Neither stage changes the profile budget.
5. Successful checkout consumes the confirmation, snapshots items, records PLACED and clears the cart atomically. Reuse returns CONFIRMATION_ALREADY_USED. Row locks serialize competing mutations, and each confirmation can reference at most one order through a unique constraint.

CONFIRMATION_TTL_SECONDS defaults to 300. A stale preview requires a new preview. Errors include a machine-readable code, typically with HTTP 409 for conflicts, 404 for unknown or inaccessible orders and 422 for invalid input. The server enforces the staged protocol. An external client can submit both requests itself, so the protocol cannot prove human consent. Genie will handle that conversation in a later phase.

## Lifecycle

ORDER_STEP_SECONDS defaults to 60 and is captured at placement. Each elapsed interval advances PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED. List, track and cancel materialize all elapsed transitions under a row lock. History stores scheduled transition times even after downtime. Cancellation evaluates the elapsed state before applying the policy. Both DELIVERED and CANCELLED are terminal. All orders and delivery times are simulated.

## PowerShell

Run the backend locally on port 8010 using the root README. These requests create a simulated evaluation account and order in the database used by that server.

```powershell
$api = 'http://127.0.0.1:8010/api'
$profile = '{"city":"Bengaluru","diet":"veg","allergens":[],"budget":1500}'
$t = Invoke-RestMethod "$api/eval/token" -Method Post -ContentType application/json -Body $profile
$h = @{Authorization="Bearer $($t.token)"}
$r = Invoke-RestMethod "$api/restaurants?limit=1" -Headers $h
$line = @{dish_id=$r.restaurants[0].dishes[0].id; quantity=1} | ConvertTo-Json
Invoke-RestMethod "$api/cart/items" -Method Post -Headers $h -ContentType application/json -Body $line
$p = Invoke-RestMethod "$api/orders/preview" -Method Post -Headers $h
$p | Select-Object restaurant,items,total,eta_minutes,additional_required
# After approving this preview:
$body = @{confirmation_id=$p.confirmation_id}
$o = Invoke-RestMethod "$api/orders" -Method Post -Headers $h -ContentType application/json -Body ($body | ConvertTo-Json)
# If $o.code is ADDITIONAL_CONFIRMATION_REQUIRED, review the increase.
# Only after separately acknowledging it:
# $body.acknowledgement = $o.acknowledgement
# $o = Invoke-RestMethod "$api/orders" -Method Post -Headers $h -ContentType application/json -Body ($body | ConvertTo-Json)
Invoke-RestMethod "$api/orders/$($o.order_id)" -Headers $h
```
