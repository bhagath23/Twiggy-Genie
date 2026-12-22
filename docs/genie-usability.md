# Genie search and conversation verification

## Root causes

- The fetched remote main SHA was f110be0. It contains the earlier evaluation changes from 25e71fb, including the generic dessert mapping and explicit ordering-verb correction. The active Render deployment SHA and its runtime profile settings were unavailable. Confirm the SHA in Render’s deployment details before attributing behavior to that revision.
- A hostname-verified, read-only Neon connection confirmed Alembic e6c0b2ab1d62 and all 120 restaurants and 3,000 dishes. A literal spelling search missed dishes with alternate spellings. Availability still depends on the caller’s city, budget, diet, allergens and open restaurants. For example, the alternate spelling now finds eligible catalogue rows in a Mumbai non-vegetarian test profile. No matching chicken biryani was listed in open Bengaluru restaurants, and vegetarian users remain ineligible.
- A live extraction for a cheapest-dosa request returned a dish name without ranking. The old LangGraph handler then forced ETA ordering on every search. Filters now accept explicit ranking, and the handler applies clear price, speed and rating terms directly. The cheapest candidate was verified against the same catalogue and caller filters.
- The old MCP search matched a whole literal dish substring. That was fragile for reordered words, regional spellings and plurals. A direct category request could be mistaken for a dish name. The earlier agent dessert mapping covered some paths, but the generic ambiguous branch ignored actionable constraints. Shared search now recognizes a bounded set of aliases and dessert terms. Agent-side routing can search without naming a dish, including a delivery-time-only request.
- Discovery stored a suggestion’s text in shared filters, so a new search could retain an old venue or dish. The agent now keeps a suggested catalogue ID separately, clears old selectors on fresh searches, and retains safety constraints. Follow-ups recheck that exact item through MCP before staging. Changes use the active cart and the existing atomic replacement operation. Preview and explicit approval remain separate.
- Provider schema validation had treated an extracted out-of-range quantity as malformed output. The intent schema now retains explicit numeric values far enough for the workflow to return a quantity-specific rejection. A bare hunger request gets one specific question without invoking a model. Valid replies use the observed result, price and ETA, and cart replies summarize relevant items.

The read-only Neon comparison used synthetic profiles with realistic city, diet, allergen and budget settings. It exercised the old and new catalogue code under representative search arguments. It did not read end-user profile or conversation data. The live chat verification used Gemini with Groq fallback, the actual MCP server and an isolated sibling PostgreSQL database. It confirmed discovery, strict budget and ETA, a grounded add, a quantity edit, a fresh preview and explicit quantity rejection. No order was created during that smoke run. Checkout approval and duplicate protection were exercised by integration tests.

## Official intent comparison

Both historical runs and the new final run attempted all 40 official intents. The new run used Gemini primary and Groq fallback, then resumed the five provider-blocked cases sequentially with pacing. Success excludes the two known dataset-blocked intents and any remaining provider failures. Mean latency is per recorded agent attempt and excludes harness backoff and pacing. Estimates use reported tokens at standard published rates. Missing token telemetry and actual billing are unavailable.

| Metric | Original baseline | Earlier comparison | Current |
| --- | ---: | ---: | ---: |
| Scorable passes | 30/37 (81.1%) | 29/35 (82.9%) | 34/38 (89.5%) |
| Passed out of all 40 | 30 | 29 | 34 |
| Scoring failures | 7 | 6 | 4 |
| Dataset-blocked | 2 | 2 | 2 |
| Remaining provider failures | 1 | 3 | 0 |
| Observed constraint violations | 0 | 0 | 0 |
| Mean attempt latency | 9.61 s | 10.68 s | 1.74 s |
| Mean tool calls per attempt | 1.02 | 0.79 | 0.93 |
| Estimated reported-token cost | $0.00528 | $0.00497 | $0.00561 |

The four scoring failures were honest no-match results. Two cities had no open eligible chicken biryani for the requested quantity and budget, and two dessert searches had no eligible dessert under the limits. The source dataset and budget rules remain intact. The test environment, fallback policy and recommendation evidence differ across runs, so the numbers are descriptive. The current evaluator uses the structured MCP-backed recommendation event and verifies its IDs and item attributes against the seeded database. Older evidence used text matching when a recommendation was not in the cart. [Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing#gemini-3.1-flash-lite) · [Groq pricing](https://console.groq.com/docs/model/openai/gpt-oss-20b)

## Reproduce

Use the supplied dataset and configured provider credentials. Use a new output file for each revision. The private output directory is Git-ignored.

```powershell
New-Item -ItemType Directory -Path evals/private -Force | Out-Null
$env:GENIE_FALLBACK_PROVIDER = 'groq'
$env:GENIE_GROQ_MODEL = 'openai/gpt-oss-20b'
.\.venv\Scripts\python -m evals.run --workers 2 --output evals/private/genie-usability-final.jsonl
.\.venv\Scripts\python -m evals.run --pace-seconds 7 --output evals/private/genie-usability-final.jsonl
.\.venv\Scripts\python -m evals.report evals/private/genie-usability-final.jsonl
```

The default fixture starts disposable Docker PostgreSQL. If Docker’s CLI is unavailable and the existing local PostgreSQL listener works, set TWIGGY_TEST_LOCAL_POSTGRES=1 in the test shell. This creates and removes only randomly named sibling test databases over loopback. It uses neither the configured Neon URL nor the development database for testing.

The deterministic regression suite passed 69 tests with the two separate live-provider smoke tests deselected. No production deployment was performed.
