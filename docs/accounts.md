# Account and storage contracts

All endpoints use JSON. Authenticated requests use `Authorization: Bearer <token>`. Password length is 12–256 characters. The examples below show response shapes with placeholders.

| Method and path | Request body | Success response |
| --- | --- | --- |
| POST /api/auth/register | `{"email":"owner@example.org","password":"<your long password>"}` | 201 `{"token":"<opaque token>"}` |
| POST /api/auth/login | Same credentials | 200 `{"token":"<new opaque token>"}` |
| POST /api/eval/token | `{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}` | 200 `{"token":"<opaque token>"}` |
| GET /api/auth/me | Bearer header | 200 `{"id":"<uuid>","email":"owner@example.org"}` |
| GET /api/profile | Bearer header | 200 profile, shown below |
| PATCH /api/profile | Bearer header and `{"budget":700}` | 200 full profile with budget 700 |

Example profile returned for the evaluation request above:

```json
{"city":"Bengaluru","diet":"veg","allergens":["peanut"],"budget":500,"address":null,"latitude":12.9716,"longitude":77.5946,"estimated":true}
```

Registration initializes Bengaluru, veg, an empty allergen list and ₹500 as editable defaults. Future ordering must confirm personal dietary constraints. Evaluation uses the supplied profile verbatim apart from canonical allergen spelling and deduplication. Each successful call creates a separate UUID, profile and token atomically. Evaluation accounts have null email and password hash. The public route admits 600 valid requests per rolling minute per worker, then returns 429. The limit resets on restart.

Registered emails are lowercased and unique. Argon2id protects passwords. Each successful login issues a fresh 32-byte random token. The database stores its SHA-256 digest and timezone-aware expiry 24 hours after issuance. Protected routes resolve ownership by digest and expiry on every request. Duplicate registration returns 409, invalid credentials return 401 and invalid request fields return 422.

## Coordinates

These fixed city reference points are estimates for accounts without supplied coordinates. The address initially stays null. A city change clears the old address and resets the estimate. Supply latitude and longitude together to replace the estimate. Supplied coordinates are user assertions.

| City | Latitude | Longitude |
| --- | ---: | ---: |
| Bengaluru | 12.9716 | 77.5946 |
| Mumbai | 19.0760 | 72.8777 |
| Delhi | 28.6139 | 77.2090 |
| Hyderabad | 17.3850 | 78.4867 |
| Chennai | 13.0827 | 80.2707 |
| Pune | 18.5204 | 73.8567 |

## Storage

Every table has a server-generated creation timestamp. The users UUID identifies the account. user_profiles uses that same key as its primary and foreign key. access_tokens references users through an indexed foreign key and has a separate expiration index. Account deletion cascades to both tables.

restaurants and dishes use the original string IDs as primary keys. Each dish references one restaurant by indexed foreign key. Restaurant city has a lookup index. Dish prices and profile budgets use integer Indian rupees. Spice level zero means non-spicy. Restaurant descriptions are retained only in the original dataset. The seed transaction upserts both tables, verifies counts and rolls back if extra catalog IDs are present.
