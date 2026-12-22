# Engineering failure log

## Phase 4 — exact dish preference

The initial replacement test requested Idli Sambar and received Idli Sambar (Combo). The catalogue's substring search accepted both and ETA ranking put the combo first. The agent now ranks exact requested dish and restaurant names ahead of other eligible substring matches, using ETA and original IDs for subsequent ties. The regression test checks the actual replacement preview.

## Phase 6A — discovery classification skipped required checkout preview

Official intent 2 produced a Jain-eligible ₹405 recommendation in the baseline but no confirmation event. Gemini treated “get me” as discovery. The agent now interprets explicit ordering verbs as staging a preview when the model classifies the food request as discovery. The live rerun produced a ₹405 preview with no order placed. See baseline.jsonl and after.jsonl under evals/.

## Phase 6A — generic dessert was searched as a literal dish name

Official intent 13 returned no eligible match in the baseline. The catalogue groups desserts by cuisine and individual dish names need not say dessert. The agent maps a generic dessert request to the catalogue Desserts cuisine, preserving price, diet and allergen filters. The live rerun offered Gulab Jamun (Large) at ₹148 and passed the rubric. Intent 20 still has no qualifying open Mumbai dessert below the stated budget. The fix does not relax user constraints. See evals/dessert-fix.jsonl for all four targeted reruns.

The comparison run initially credited intent 20 for a ₹136 Vada Pav suggestion because the official expectation lists budget and allergen checks only. The reporting rubric now also checks dessert category against the seeded restaurant ID. The comparison result is scored as a failure, and the targeted fix correctly reports no eligible match within budget.

### Remaining failures and measurement limits

Both 40-case runs are retained. Baseline scored 30/37 eligible for scoring. The ordering-verb comparison scored 29/35 after category adjudication. Denominators differ due to exhausted provider retries, so those rates alone do not establish an overall improvement. The dessert change was evaluated separately. Intent 36 exhausted retries in the comparison and passed on the targeted rerun with two chicken biryanis and a committed ₹462 preview. Some recommendation matches could not be uniquely resolved by name and price and received no verified item credit. The live Gemini smoke test also encountered AGENT_UNAVAILABLE during the suite and on a separate retry. All 47 tests excluding that live smoke test passed.
